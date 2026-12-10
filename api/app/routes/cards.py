from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from app.card_images import display_image_url
from app.card_products import SQL_JOIN, SQL_PRODUCT
from app.catalogue_titles import stored_view_title
from app.set_titles import ja_sets_titled, set_view_title
from app.cardmarket import mapping_from_row, variants_for_row
from app.price_sources import scan_finishes, scan_prices, trend_for_url
from app.reverse_holos import REVERSE_SQL, with_reverse
from app.market_stats import capabilities
from app.recognition.language import expand_language
from app.set_totals import set_total
from app.schemas import CardMarket, CardmarketVariant, CardSearchResponse, CardSummary
from app.visual_aliases import visual_image_owner

router = APIRouter()

# Newest expansions first; a set with no known date goes last. Then by set and
# by the printed number, read as a number, so 2 comes before 10.
_RELEASES = (
    " LEFT JOIN set_releases ON set_releases.language = cards.language"
    " AND set_releases.set_id = cards.set_id"
)
# Pokémon TCG Pocket cards (sets A1, B2a, P-A ...) are digital only. They have
# no Cardmarket listing and cannot be collected, so search leaves them out.
_PHYSICAL = (
    "NOT (cards.language = 'en'"
    " AND (cards.set_id = 'P-A' OR cards.set_id GLOB '[AB][0-9]*'))"
)
# Unseen Forces Unown Collection (exu) lists the 28 Unown of Unseen Forces a second time. The
# ex10 rows are the same cards and hold the image, the vectors and the Cardmarket page, so a
# search and the set list show each Unown once. A card asked for by its id, or one the user
# owns, is still returned.
_LISTED_ONCE = "NOT (cards.language = 'en' AND cards.set_id = 'exu')"


def _species(row) -> list[int]:  # noqa: ANN001
    """The card's `species` column (a JSON list of dex numbers), or none."""
    try:
        value = json.loads(row["species"] or "[]")
    except (IndexError, KeyError, TypeError, ValueError):
        return []
    return [n for n in value if isinstance(n, int)] if isinstance(value, list) else []


def _summary(row, catalog=None) -> CardSummary:  # noqa: ANN001
    image_url = display_image_url(row, catalog)
    owner = visual_image_owner(row, catalog)
    mapping = mapping_from_row(row)
    url = mapping.public_url()
    return CardSummary(
        id=row["id"],
        name=row["name"],
        view_title=stored_view_title(row),
        set_id=row["set_id"],
        set_name=row["set_name"],
        collector_number=row["collector_number"],
        set_total=set_total(catalog, row["language"], row["set_id"]) if catalog is not None else None,
        language=row["language"],
        rarity="" if str(row["rarity"] or "").strip().lower() in ("none", "null") else str(row["rarity"] or ""),
        species=_species(row),
        market=_market(row),
        has_image=bool(image_url),
        image_url=image_url,
        image_owner_id=owner["id"] if owner is not row else None,
        variants=with_reverse(json.loads(row["variants_json"] or "{}"), row),
        cardmarket_url=url,
        # Only alongside the verified URL it was stored with.
        cardmarket_id=mapping.product_id if url else None,
        cardmarket_prices=scan_prices(catalog, row["id"], url) if catalog is not None else [],
        **(scan_finishes(catalog, row["id"]) if catalog is not None else {}),
    )


# Choose one EUR source for the whole market block, then its normal/holo
# figures. A TCGplayer USD price can never enter this CTE. Cardmarket's -holo
# columns are reverse holo sales, so only a reverse-only printing reads them
# first; a holo rare or ex card is priced from the plain columns.
_HOLO = "(NOT COALESCE(json_extract(cards.variants_json, '$.normal'), 0) AND NOT COALESCE(json_extract(cards.variants_json, '$.holo'), 0) AND COALESCE(json_extract(cards.variants_json, '$.reverse'), 0))"
_GUIDE = "(COALESCE(g.trend>0, 0) OR COALESCE(g.trend_holo>0, 0))"
_DEX = "CASE WHEN json_valid(t.cardmarket_json) THEN t.cardmarket_json ELSE '{}' END"
_EUR = f"json_valid(t.cardmarket_json) AND COALESCE(json_extract({_DEX}, '$.unit'), 'EUR')='EUR'"
_BELOW_AVERAGE_RULE = "CASE WHEN m_change_30d IS NOT NULL AND m_sales_days_30 IS NOT NULL THEN m_change_30d<=-0.15 AND m_sales_days_30>=8 ELSE m_trend<=m_avg30*0.90 AND m_avg7<=m_avg30 END"
_FIELDS = ('low', 'trend', 'avg1', 'avg7', 'avg30')
_RAW = ', '.join(
    f"CASE WHEN {_GUIDE} THEN g.{field}{suffix} WHEN {_EUR} AND json_type({_DEX}, '$.{field}{'-holo' if suffix else ''}') IN ('integer', 'real') THEN json_extract({_DEX}, '$.{field}{'-holo' if suffix else ''}') END AS {field}{suffix}"
    for field in _FIELDS for suffix in ('', '_holo')
)


def _chosen(field: str) -> str:
    normal, holo = f"cards.{field}", f"cards.{field}_holo"
    return f"CASE WHEN {_HOLO} THEN COALESCE(CASE WHEN {holo}>0 THEN {holo} END, CASE WHEN {normal}>0 THEN {normal} END) ELSE COALESCE(CASE WHEN {normal}>0 THEN {normal} END, CASE WHEN {holo}>0 THEN {holo} END) END"


_MARKET_SELECT = ', '.join(f"{_chosen(field)} AS m_{field}" for field in _FIELDS)
_CTE = f"""WITH raw_prices AS (
    SELECT cards.*, set_releases.release_date,
      CASE WHEN {_GUIDE} THEN g.guide_date WHEN {_EUR} THEN COALESCE(json_extract({_DEX}, '$.updated'), t.fetched_at) END AS m_date,
      CASE WHEN {_GUIDE} THEN 'cardmarket_file' WHEN {_EUR} AND t.cardmarket_json IS NOT NULL THEN 'tcgdex' END AS m_source,
      {_RAW},
      COALESCE(fix.plain, 0) AS m_fix_plain, COALESCE(fix.holo, 0) AS m_fix_holo,
      {SQL_PRODUCT} AS m_product
    FROM cards{_RELEASES}
    {SQL_JOIN}
    LEFT JOIN cardmarket_guide g ON g.id_product={SQL_PRODUCT}
    LEFT JOIN cardmarket_trend_repairs fix ON fix.id_product={SQL_PRODUCT}
    LEFT JOIN tcgdex_prices t ON t.card_id=cards.id
), priced AS (
    SELECT cards.*,
      CASE WHEN {_HOLO} AND cards.trend_holo>0 OR NOT {_HOLO} AND NOT COALESCE(cards.trend>0, 0) AND cards.trend_holo>0 THEN 'holo' ELSE 'normal' END AS m_basis,
      {_MARKET_SELECT}, s.trend_7d_ago, s.trend_30d_ago,
      s.sales_days_30 AS m_sales_days_30, s.weekly_min_change
    FROM raw_prices cards LEFT JOIN card_market_stats s
      ON s.id_product=cards.m_product AND s.as_of=SUBSTR(cards.m_date, 1, 10)
      AND cards.m_source='cardmarket_file'
      AND s.basis=CASE WHEN {_HOLO} THEN 'holo' ELSE 'normal' END
), market_cards AS (
    SELECT *, m_avg7 / NULLIF(m_avg30, 0) - 1 AS m_momentum,
      m_trend / NULLIF(m_avg30, 0) - 1 AS m_discount,
      1 - m_low / NULLIF(m_trend, 0) AS m_under_trend,
      m_trend / NULLIF(trend_7d_ago, 0) - 1 AS m_change_7d,
      m_trend / NULLIF(trend_30d_ago, 0) - 1 AS m_change_30d
    FROM priced
), signals AS (
    SELECT *, CASE WHEN m_trend IS NULL OR m_avg7 IS NULL OR m_avg30 IS NULL THEN NULL
      ELSE m_trend>=2 AND ({_BELOW_AVERAGE_RULE}) END AS m_below_average
    FROM market_cards
) """

SEARCH_PRESETS = [
    {"id": "trending_up", "label": "Trending up", "icon": "trending_up", "params": {"preset": "trending_up", "sort": "momentum"}},
    {"id": "below_average", "label": "Below its average", "icon": "trending_down", "params": {"preset": "below_average", "sort": "discount"}},
    {"id": "under_trend", "label": "Listed under trend", "icon": "euro", "params": {"preset": "under_trend", "sort": "under_trend"}},
    {"id": "new_set", "label": "Set chase cards", "icon": "star", "params": {"preset": "new_set", "sort": "price_desc"}},
    {"id": "biggest_drops", "label": "Biggest drops", "icon": "trending_down", "params": {"preset": "biggest_drops", "sort": "momentum_asc"}},
]


def _market(row) -> CardMarket | None:
    if "m_date" not in row.keys() or row["m_date"] is None:
        return None
    source = row["m_source"]
    # The 7-day average stands in for a trend Cardmarket published broken.
    if source == "cardmarket_file" and row["m_fix_holo" if row["m_basis"] == "holo" else "m_fix_plain"]:
        source = "cardmarket_file_avg7"
    return CardMarket(basis=row["m_basis"], source=source, as_of=row["m_date"], below_average=row["m_below_average"], **{
        field: row[f"m_{field}"] for field in ("low", "trend", "avg1", "avg7", "avg30", "momentum", "discount", "under_trend", "change_7d", "change_30d", "sales_days_30")
    })


@router.get("/sets")
def search_sets(request: Request, language: str = "") -> list[dict]:
    catalog = request.app.state.dbs.catalog
    # Reloading a snapshot replaces the catalogue connection. In-place imports
    # change total_changes/data_version and invalidate this small metadata cache.
    state = request.app.state
    signature = (catalog, catalog.total_changes, catalog.execute("PRAGMA data_version").fetchone()[0])
    cached = getattr(state, "search_sets_cache", None)
    if cached is None or cached[0] != signature:
        rows = catalog.execute(f"""SELECT cards.language, cards.set_id, MAX(cards.set_name) AS set_name,
            set_releases.release_date, set_releases.era, COUNT(*) AS cards FROM cards{_RELEASES}
            WHERE {_PHYSICAL} AND {_LISTED_ONCE}
            GROUP BY cards.language, cards.set_id, set_releases.release_date, set_releases.era
            ORDER BY release_date IS NULL, release_date DESC, set_name, cards.language, cards.set_id""").fetchall()
        # An expansion's market value: the sum of its cards' euro trends, as
        # search prices them. Sets with no priced card have none.
        values = {
            (row["language"], row["set_id"]): row["value"]
            for row in catalog.execute(f"""{_CTE}
                SELECT cards.language, cards.set_id, ROUND(SUM(m_trend), 2) AS value
                FROM signals cards WHERE {_PHYSICAL} AND {_LISTED_ONCE} AND m_trend > 0
                GROUP BY cards.language, cards.set_id""").fetchall()
        }
        cached = (signature, [
            {**dict(row), "value": values.get((row["language"], row["set_id"]))} for row in rows
        ])
        state.search_sets_cache = cached
    langs = expand_language(language) if language and language != "auto" else ()
    return [
        {**item, "set_view_title": set_view_title(item["language"], item["set_id"])}
        for item in cached[1] if not langs or item["language"] in langs
    ]


@router.get("/search-options")
def search_options(
    request: Request,
    set_key: Annotated[str | None, Query(alias="set", max_length=64)] = None,
) -> dict:
    """The rarities search can filter by, with how many cards have each.

    Digital-only Pocket cards are left out, as search leaves them out. With
    `set` (`ja:SV10`), only the rarities of that expansion's cards.
    """
    where = [
        "cards.rarity IS NOT NULL",
        "LOWER(TRIM(cards.rarity)) NOT IN ('', 'none', 'null')",
        _PHYSICAL,
        _LISTED_ONCE,
    ]
    params: list[str] = []
    if set_key and ":" in set_key:
        language, set_id = set_key.split(":", 1)
        where.append("cards.language = ? AND cards.set_id = ?")
        params.extend([language, set_id])
    rows = request.app.state.dbs.catalog.execute(
        f"""SELECT LOWER(TRIM(cards.rarity)) AS value, MIN(TRIM(cards.rarity)) AS label,
            COUNT(*) AS cards FROM cards WHERE {' AND '.join(where)}
            GROUP BY LOWER(TRIM(cards.rarity)) ORDER BY value""",
        params,
    ).fetchall()
    return {"rarities": [dict(row) for row in rows], "history": capabilities(request.app.state.dbs.catalog)}



@router.get("/cards", response_model=CardSearchResponse)
def search_cards(
    request: Request,
    q: Annotated[str, Query(max_length=80)] = "",
    language: Annotated[str, Query(max_length=16)] = "",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    sets: Annotated[list[str] | None, Query(alias="set")] = None,
    min_price: Annotated[float | None, Query(ge=0, allow_inf_nan=False)] = None,
    max_price: Annotated[float | None, Query(ge=0, allow_inf_nan=False)] = None,
    sort: str = "newest",
    preset: str = "",
    momentum_min: Annotated[float | None, Query(allow_inf_nan=False)] = None,
    momentum_max: Annotated[float | None, Query(allow_inf_nan=False)] = None,
    sold_recently: bool = False,
    rarity: Annotated[list[str] | None, Query()] = None,
    finish: str = "",
    category: str = "",
    released_after: date | None = None,
    released_before: date | None = None,
    ownership: str = 'any',
    owned_ids: Annotated[list[str] | None, Query()] = None,
    card_ids: Annotated[list[str] | None, Query()] = None,
    versions: bool = False,
    exclude_chinese: bool = False,
) -> CardSearchResponse:
    """Filter before paging, with the identical predicates for the total."""
    if min_price is not None and max_price is not None and min_price > max_price:
        raise HTTPException(422, "Minimum price exceeds maximum price")
    if released_after and released_before and released_after > released_before:
        raise HTTPException(422, "Invalid release date range")
    catalog = request.app.state.dbs.catalog
    clauses, params = [_PHYSICAL], []
    chase_scope, chase_params = [_PHYSICAL, _LISTED_ONCE, "m_trend>0"], []
    if card_ids is None and ownership != 'only_owned':
        clauses.append(_LISTED_ONCE)
    explicit_set = bool(sets)
    if ownership not in ('any', 'hide_owned', 'only_owned'):
        raise HTTPException(422, "Unknown ownership filter")
    if ownership != 'any':
        membership = "cards.id IN (SELECT value FROM json_each(?))"
        clauses.append(membership if ownership == 'only_owned' else 'NOT (' + membership + ')')
        params.append(json.dumps(owned_ids or []))
    if card_ids is not None:
        clauses.append("cards.id IN (SELECT value FROM json_each(?))")
        params.append(json.dumps(card_ids))
    query = q.strip()
    # A printed number such as 145/189 is the collector number and the set's
    # printed total; it is matched on the columns, not through the text index.
    numbers = re.findall(r"([A-Za-z0-9]+)\s*/\s*([A-Za-z0-9]+)", query)
    remaining = re.sub(r"[A-Za-z0-9]+\s*/\s*[A-Za-z0-9]+", " ", query)
    # Set IDs are not in the name index. Resolve complete codes against catalogue
    # metadata first, preserving language and numeric groups (sv08.5 == SV8.5).
    def code_key(value: str) -> str:
        return re.sub(r"\d+", lambda match: str(int(match[0])), value.casefold())

    known_sets: dict[str, list[dict]] = {}
    for item in search_sets(request):
        known_sets.setdefault(code_key(item["set_id"]), []).append(item)

    def extract_set(match: re.Match) -> str:
        nonlocal explicit_set
        value = match[0]
        lang, code = value.split(":", 1) if ":" in value else (None, value)
        matches = [item for item in known_sets.get(code_key(code), [])
                   if lang is None or item["language"].casefold() == lang.casefold()]
        if not matches:
            return value
        options, values = [], []
        for item in matches:
            options.append("(cards.language=? AND cards.set_id=?)")
            values.extend([item["language"], item["set_id"]])
        clause = "(" + " OR ".join(options) + ")"
        clauses.append(clause)
        params.extend(values)
        chase_scope.append(clause)
        chase_params.extend(values)
        explicit_set = True
        return " "

    remaining = re.sub(r"(?<![\w:])(?:[A-Za-z]{2}:)?[A-Za-z][A-Za-z0-9]*(?:[.-][A-Za-z0-9]+)*(?![\w:])", extract_set, remaining)
    for number, total in numbers:
        clauses.append("LOWER(LTRIM(cards.collector_number, '0'))=LOWER(LTRIM(?, '0'))")
        params.append(number)
        if total.isdigit():
            # Unknown totals cannot establish an exact printed-number match.
            clauses.append("(SELECT official_total FROM set_totals st WHERE st.language=cards.language AND st.set_id=cards.set_id)=?")
            params.append(int(total))
    remaining = remaining.strip()
    if remaining and any(ord(char) > 0x2E80 for char in remaining):
        for word in remaining.split():
            clauses.append("(cards.name LIKE ? OR cards.set_name LIKE ? OR cards.collector_number LIKE ?)")
            params.extend([f"%{word}%"] * 3)
    else:
        tokens = re.findall(r"[A-Za-z0-9]+", remaining)
        if tokens:
            # Quoted so a word like "and" or "not" is not read as an operator.
            def fts(words: list[str]) -> str:
                return " ".join(f'"{word}"*' for word in words)

            titled, used = ja_sets_titled(tokens)
            if titled:
                # A Japanese expansion's English title finds its cards too; the
                # other words still search them. Additive: nothing found by the
                # catalogue's own names is lost.
                rest = [token for token in tokens if token not in used]
                ja_scope = (
                    f"(cards.language='ja' AND cards.set_id IN ({','.join('?' for _ in titled)})"
                    + (" AND cards.id IN (SELECT id FROM cards_fts WHERE cards_fts MATCH ?)" if rest else "")
                    + ")"
                )
                clauses.append(f"(cards.id IN (SELECT id FROM cards_fts WHERE cards_fts MATCH ?) OR {ja_scope})")
                params.extend([fts(tokens), *titled, *([fts(rest)] if rest else [])])
            else:
                clauses.append("cards.id IN (SELECT id FROM cards_fts WHERE cards_fts MATCH ?)")
                params.append(fts(tokens))
    langs = expand_language(language) if language and language != "auto" else ()
    if langs:
        clause = f"cards.language IN ({','.join('?' for _ in langs)})"
        clauses.append(clause)
        params.extend(langs)
        chase_scope.append(clause)
        chase_params.extend(langs)
    elif exclude_chinese:
        # The app hides Chinese cards, so its "All languages" leaves them out
        # here: dropped after paging, whole pages would come back empty.
        clause = "cards.language NOT LIKE 'zh%'"
        clauses.append(clause)
        chase_scope.append(clause)
    if sets:
        scope_start = len(params)
        options = []
        for value in sets:
            if ':' in value:
                lang, set_id = value.split(':', 1)
                options.append("(cards.language=? AND cards.set_id=?)")
                params.extend([lang, set_id])
            else:
                options.append("cards.set_id=?")
                params.append(value)
        clause = '(' + ' OR '.join(options) + ')'
        clauses.append(clause)
        chase_scope.append(clause)
        chase_params.extend(params[scope_start:])
    for value, expression in ((min_price, "m_trend>=?"), (max_price, "m_trend<=?"),
                              (momentum_min, "m_momentum>=?"), (momentum_max, "m_momentum<=?"),
                              (released_after, "release_date>=?"), (released_before, "release_date<=?")):
        if value is not None:
            clauses.append(expression)
            params.append(value.isoformat() if isinstance(value, date) else value)
    if sold_recently:
        clauses.append("m_avg1>0")
    if rarity:
        clauses.append(f"LOWER(TRIM(cards.rarity)) IN ({','.join('?' for _ in rarity)})")
        params.extend(value.strip().lower() for value in rarity)
    if finish:
        key = {"normal": "normal", "holo": "holo", "reverse": "reverse"}.get(finish)
        if key is None:
            raise HTTPException(422, "Unknown finish")
        # A reverse is the corrected one: see app/reverse_holos.py.
        clauses.append(REVERSE_SQL if key == "reverse" else f"json_extract(cards.variants_json, '$.{key}')=1")
    if category:
        clauses.append("LOWER(cards.category)=?")
        params.append(category.lower())
    rules = {
        "trending_up": ("CASE WHEN m_change_30d IS NOT NULL AND m_sales_days_30 IS NOT NULL THEN m_change_7d>0 AND m_change_30d>0 AND m_sales_days_30>=8 ELSE m_avg7>=m_avg30*1.10 AND m_trend>=m_avg30*1.05 END", "momentum"),
        "below_average": (_BELOW_AVERAGE_RULE, "discount"),
        "under_trend": ("m_low<=m_trend*0.80 AND m_trend>=5", "under_trend"),
        "biggest_drops": ("CASE WHEN m_change_7d IS NOT NULL THEN m_change_7d<=-0.15 ELSE m_avg7<=m_avg30*0.85 END", "change_7d_asc" if capabilities(catalog)['change_7d'] else "momentum_asc"),
        "steady_climbers": ("m_change_30d>0 AND weekly_min_change>=-0.05 AND m_sales_days_30 IS NOT NULL", "change_30d"),
    }
    if preset in rules:
        rule, sort = rules[preset]
        clauses.extend(["m_trend>=2 AND m_avg7>0 AND m_avg30>0", rule])
    cte, source, cte_params = _CTE, "signals", []
    if preset == "new_set":
        # Rank the set itself before text, price, rarity and ownership filters.
        # Narrowing a search must not promote its eleventh card into the chase list.
        # Only unsearched browsing defaults to recent releases. A name/number
        # search should find chase cards from sets of any age (or unknown date).
        if not explicit_set and not query:
            today = date.today()
            chase_scope.append("release_date>=? AND release_date<=?")
            chase_params.extend([(today - timedelta(days=90)).isoformat(), today.isoformat()])
        cte += ", chase_ranked AS (SELECT cards.*, ROW_NUMBER() OVER (PARTITION BY cards.language, cards.set_id ORDER BY m_trend DESC, cards.id) AS chase_rank FROM signals cards WHERE " + " AND ".join(chase_scope) + ") "
        source, cte_params, sort = "chase_ranked", chase_params, "price_desc"
        clauses.append("chase_rank<=10")
    orders = {
        "newest": "release_date IS NULL, release_date DESC, cards.set_name, CAST(cards.collector_number AS INTEGER), cards.collector_number",
        "price_desc": "m_trend IS NULL, m_trend DESC",
        "price_asc": "m_trend IS NULL, m_trend ASC",
        "momentum": ("COALESCE(m_change_7d, m_momentum) IS NULL, COALESCE(m_change_7d, m_momentum) DESC" if preset == 'trending_up' else "m_momentum IS NULL, m_momentum DESC"),
        "momentum_asc": "m_momentum IS NULL, m_momentum ASC",
        "discount": ("CASE WHEN m_sales_days_30 IS NOT NULL THEN COALESCE(m_change_30d, m_discount) ELSE m_discount END ASC" if preset == 'below_average' else "m_discount IS NULL, m_discount ASC"),
        "under_trend": "m_under_trend IS NULL, m_under_trend DESC",
        "change_7d": "m_change_7d IS NULL, m_change_7d DESC",
        "change_7d_asc": "m_change_7d IS NULL, m_change_7d ASC",
        "change_30d": "m_change_30d IS NULL, m_change_30d DESC",
        "change_30d_asc": "m_change_30d IS NULL, m_change_30d ASC",
        "number": "cards.language, cards.set_id, CAST(cards.collector_number AS INTEGER), cards.collector_number",
    }
    where = ' AND '.join(clauses)
    order = orders.get(sort, orders["newest"])
    rows = catalog.execute(cte + f"SELECT cards.* FROM {source} cards WHERE {where} ORDER BY {order}, cards.id LIMIT ? OFFSET ?", (*cte_params, *params, limit, offset)).fetchall()
    total = catalog.execute(cte + f"SELECT COUNT(*) AS n FROM {source} cards WHERE {where}", (*cte_params, *params)).fetchone()["n"]
    items = [_summary(row, catalog) for row in rows]
    if versions:
        # Asked for by the app's search, which lists every version of a card
        # as its own result: each card's listings with their trends.
        for row, item in zip(rows, items):
            item.cardmarket_variants = _versions(catalog, row)
    return CardSearchResponse(items=items, total=total)


class CardSearchBody(BaseModel):
    model_config = ConfigDict(extra='forbid', populate_by_name=True)
    q: str = Field(default='', max_length=80)
    language: str = Field(default='', max_length=16)
    limit: int = Field(default=20, ge=1, le=50)
    offset: int = Field(default=0, ge=0)
    sets: list[str] | None = Field(default=None, alias='set', max_length=1000)
    min_price: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    max_price: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    sort: str = 'newest'
    preset: str = ''
    momentum_min: float | None = Field(default=None, allow_inf_nan=False)
    momentum_max: float | None = Field(default=None, allow_inf_nan=False)
    sold_recently: bool = False
    rarity: list[str] | None = None
    finish: str = ''
    category: str = ''
    released_after: date | None = None
    released_before: date | None = None
    ownership: Literal['any', 'hide_owned', 'only_owned'] = 'any'
    owned_ids: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(default_factory=list, max_length=50000)
    card_ids: list[Annotated[str, Field(min_length=1, max_length=200)]] | None = Field(default=None, max_length=1000)
    versions: bool = False
    exclude_chinese: bool = False


@router.post('/cards/search', response_model=CardSearchResponse)
def search_cards_body(request: Request, body: CardSearchBody) -> CardSearchResponse:
    return search_cards(request, **body.model_dump())


@router.get("/cards/{card_id}", response_model=CardSummary)
def get_card(card_id: str, request: Request) -> CardSummary:
    row = request.app.state.dbs.catalog.execute(
        "SELECT * FROM cards WHERE id = ?", (card_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Card not found")
    catalog = request.app.state.dbs.catalog
    summary = _summary(row, catalog)
    summary.cardmarket_variants = _versions(catalog, row)
    return summary


def _versions(catalog, row) -> list[CardmarketVariant]:  # noqa: ANN001
    """The card's Cardmarket listings, each with its own trend, so the app can
    tell copies apart by price (a Master Ball pattern, a stamped promo) before
    any listing is read."""
    return [
        CardmarketVariant.model_validate({**variant, "trend": trend_for_url(catalog, variant["url"])})
        for variant in variants_for_row(catalog, row)
    ]


IMAGE_ROUTE_CACHE_CONTROL = "public, max-age=86400"


@router.get("/cards/{card_id}/image")
def card_image(card_id: str, request: Request) -> FileResponse:
    row = request.app.state.dbs.catalog.execute(
        "SELECT * FROM cards WHERE id = ?", (card_id,)
    ).fetchone()
    if row is not None:
        row = visual_image_owner(row, request.app.state.dbs.catalog)
    if row is None or not row["has_image"] or not row["image_path"]:
        raise HTTPException(status_code=404, detail="Card image not found")
    path = Path(row["image_path"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Card image not found")
    media = "image/webp" if path.suffix.lower() == ".webp" else "image/jpeg"
    # A day of caching lets Cloudflare and the phone absorb repeat loads; a
    # catalogue release that replaces a picture shows within that day.
    return FileResponse(path, media_type=media, headers={"Cache-Control": IMAGE_ROUTE_CACHE_CONTROL})
