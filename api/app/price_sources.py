"""Prices that need no browser: Cardmarket's nightly file and TCGdex.

A scan gets the best price already on file for each candidate, in this order:
a listing sample still inside its fresh window (live), Cardmarket's price
file, TCGdex (its Cardmarket part first, then TCGplayer), and last of all an
older listing sample. Every price carries the source it came from.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from app.card_products import product_for
from app.cardmarket import prices_from_market, snapshot_record
from app.config import Settings
from app.reverse_holos import with_reverse

log = logging.getLogger("price.sources")

GUIDE_COLUMNS = (
    "avg", "low", "trend", "avg1", "avg7", "avg30",
    "avg-holo", "low-holo", "trend-holo", "avg1-holo", "avg7-holo", "avg30-holo",
)
# A file that shrinks by more than this against the last import is treated as
# damaged and kept out.
MIN_KEEP_RATIO = 0.5
# Cardmarket's listing filter for reverse holo copies of a product.
REVERSE_HOLO_FILTER = "isReverseHolo"


# What a file figure is tagged with: the trend, or the 7-day average standing
# in for a trend Cardmarket published broken.
FILE_SOURCE = "cardmarket_file"
FILE_AVG7_SOURCE = "cardmarket_file_avg7"


def trend_is_broken(trend: Any, low: Any, avg7: Any) -> bool:
    """A trend far below both the lowest listing and the week's sales.

    Cardmarket's file now and then gives a card that sells for tens of euros
    a trend of a few cents. About one product in two hundred; the 7-day
    average is the file's figure closest to a sound trend.
    """
    trend, low, avg7 = _number(trend), _number(low), _number(avg7)
    if not trend or not low or not avg7 or trend <= 0:
        return False
    return trend < low * 0.5 and trend < avg7 * 0.25


def repair_trends(entry: dict[str, Any]) -> tuple[dict[str, Any], bool, bool]:
    """The entry with each broken trend replaced by its 7-day average, and
    whether the plain and the -holo trend were replaced."""
    plain = trend_is_broken(entry.get("trend"), entry.get("low"), entry.get("avg7"))
    holo = trend_is_broken(entry.get("trend-holo"), entry.get("low-holo"), entry.get("avg7-holo"))
    if not plain and not holo:
        return entry, False, False
    fixed = dict(entry)
    if plain:
        fixed["trend"] = entry["avg7"]
    if holo:
        fixed["trend-holo"] = entry["avg7-holo"]
    return fixed, plain, holo


def _keep_repairs(conn: sqlite3.Connection, repairs: list[tuple[int, int, int]]) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS cardmarket_trend_repairs ("
        "id_product INTEGER PRIMARY KEY, plain INTEGER NOT NULL, holo INTEGER NOT NULL)"
    )
    conn.execute("DELETE FROM cardmarket_trend_repairs")
    conn.executemany("INSERT INTO cardmarket_trend_repairs VALUES (?, ?, ?)", repairs)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def parse_guide(payload: Any) -> tuple[str, list[dict[str, Any]]]:
    """Return (guide date, entries) from Cardmarket's price guide JSON."""
    if not isinstance(payload, dict) or not isinstance(payload.get("priceGuides"), list):
        raise ValueError("Not a Cardmarket price guide")
    created = str(payload.get("createdAt") or "")
    try:
        stamp = datetime.strptime(created, "%Y-%m-%dT%H:%M:%S%z")
        date = stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        date = _now()
    rows = [
        entry for entry in payload["priceGuides"]
        if isinstance(entry, dict) and isinstance(entry.get("idProduct"), int)
    ]
    return date, rows


def import_guide(conn: sqlite3.Connection, payload: Any, history: Any = None) -> int:
    """Replace the stored guide with this file. Returns the rows stored.

    ``history`` is the connection that keeps one row per product per day.
    A failure there leaves the import done."""
    date, rows = parse_guide(payload)
    # A broken trend is replaced once, here: every price, total, chart and
    # change read from the stored file then follows the 7-day average.
    repairs: list[tuple[int, int, int]] = []
    for index, entry in enumerate(rows):
        rows[index], plain, holo = repair_trends(entry)
        if plain or holo:
            repairs.append((entry["idProduct"], int(plain), int(holo)))
    previous = conn.execute("SELECT row_count FROM cardmarket_guide_meta WHERE id = 1").fetchone()
    if not rows:
        raise ValueError("Price guide has no products")
    if previous and len(rows) < previous["row_count"] * MIN_KEEP_RATIO:
        raise ValueError("Price guide is much smaller than the last import")
    columns = [name.replace("-", "_") for name in GUIDE_COLUMNS]
    sql = (
        f"INSERT OR REPLACE INTO cardmarket_guide (id_product, {', '.join(columns)}, guide_date) "
        f"VALUES (?, {', '.join('?' for _ in columns)}, ?)"
    )
    with conn:
        conn.execute("DELETE FROM card_market_stats")
        conn.executemany(
            sql,
            [
                (entry["idProduct"], *(_number(entry.get(name)) for name in GUIDE_COLUMNS), date)
                for entry in rows
            ],
        )
        conn.execute("DELETE FROM cardmarket_guide WHERE guide_date != ?", (date,))
        _keep_repairs(conn, repairs)
        conn.execute(
            "INSERT OR REPLACE INTO cardmarket_guide_meta (id, guide_date, row_count, imported_at) "
            "VALUES (1, ?, ?, ?)",
            (date, len(rows), _now()),
        )
        from app.config import get_settings
        from app.price_moves import record_guide_spikes

        record_guide_spikes(conn, date, rows, get_settings(), _now())
    if history is not None:
        try:
            from app.price_history import record_guide

            stored = record_guide(
                history,
                date,
                (
                    {
                        "id_product": entry["idProduct"],
                        **{name.replace("-", "_"): _number(entry.get(name)) for name in GUIDE_COLUMNS},
                    }
                    for entry in rows
                ),
            )
            log.info("price history stored rows=%s", stored)
            from app.market_stats import rebuild

            rebuild(conn, history, date)
        except Exception as exc:
            log.info("price history failed error=%s", type(exc).__name__)
            try:
                history.rollback()
            except Exception:
                pass
    return len(rows)


def guide_market(conn: sqlite3.Connection, product_id: int | None) -> dict[str, Any] | None:
    if not product_id:
        return None
    row = conn.execute("SELECT * FROM cardmarket_guide WHERE id_product = ?", (product_id,)).fetchone()
    if row is None:
        return None
    market: dict[str, Any] = {"unit": "EUR", "updated": row["guide_date"]}
    for name in GUIDE_COLUMNS:
        market[name] = row[name.replace("-", "_")]
    try:
        fixed = conn.execute(
            "SELECT plain, holo FROM cardmarket_trend_repairs WHERE id_product = ?", (product_id,)
        ).fetchone()
    except sqlite3.Error:  # a catalogue from before the table
        fixed = None
    market["trend-avg7"] = bool(fixed and fixed["plain"])
    market["trend-holo-avg7"] = bool(fixed and fixed["holo"])
    return market


def file_source(market: dict[str, Any] | None, *, reverse: bool = False, holo_first: bool = False) -> str:
    """The tag of the file's trend as `market_trend` and the price lists read
    it: the 7-day average's when that stands in for the column used."""
    if not market:
        return FILE_SOURCE
    order = ("trend-holo",) if reverse else ("trend-holo", "trend") if holo_first else ("trend", "trend-holo")
    for key in order:
        value = _number(market.get(key))
        if value and value > 0:
            return FILE_AVG7_SOURCE if market.get(f"{key}-avg7") else FILE_SOURCE
    return FILE_SOURCE


def refresh_guide(conn: sqlite3.Connection, settings: Settings, history: Any = None) -> int:
    response = httpx.get(settings.price_guide_url, timeout=60, follow_redirects=True)
    response.raise_for_status()
    count = import_guide(conn, response.json(), history)
    log.info("price guide imported rows=%s", count)
    return count


def _holo_first(variants: dict[str, Any]) -> bool:
    """A printing that only exists as a reverse holo.

    Cardmarket's -holo columns are reverse holo sales. A holo rare or an ex
    card is sold as the plain product, so its price is in the plain columns.
    """
    return (
        not variants.get("normal")
        and not variants.get("holo")
        and bool(variants.get("reverse"))
    )


# The guide's figures that have a holo twin.
_HOLO_FIELDS = ("low", "trend", "avg", "avg1", "avg7", "avg30")


def _swap_holo(market: dict[str, Any]) -> dict[str, Any]:
    swapped = dict(market)
    for name in _HOLO_FIELDS:
        holo = market.get(f"{name}-holo")
        if holo:
            swapped[name] = holo
            swapped[f"{name}-holo"] = market.get(name)
    return swapped


def _reverse_only(market: dict[str, Any]) -> dict[str, Any]:
    """The -holo figures as the plain ones, with no fallback to normal sales."""
    reverse = {key: value for key, value in market.items() if not key.endswith("-holo")}
    for name in _HOLO_FIELDS:
        reverse[name] = market.get(f"{name}-holo")
    return reverse


def finishes(variants: dict[str, Any]) -> list[str]:
    """The finishes a collector picks between, the plain one first.

    Empty when the card comes in one finish only. A reverse-only printing is
    already priced from the reverse holo columns, so it offers no choice.
    """
    if not variants.get("reverse"):
        return []
    if variants.get("normal"):
        return ["normal", "reverse"]
    if variants.get("holo"):
        return ["holo", "reverse"]
    return []


def _tag(prices: list[dict[str, Any]], source: str, as_of: str | None) -> list[dict[str, Any]]:
    return [{**price, "source": source, "as_of": as_of, "stale": False} for price in prices]


def _tcgplayer_prices(block: dict[str, Any], variants: dict[str, Any]) -> list[dict[str, Any]]:
    currency = str(block.get("unit") or "USD")
    finishes = {
        key: value for key, value in block.items()
        if isinstance(value, dict) and _number(value.get("marketPrice"))
    }
    if not finishes:
        return []
    order = [key for key in ("normal", "holo", "reverse") if variants.get(key)]
    key = next((item for item in order if item in finishes), next(iter(finishes)))
    chosen = finishes[key]
    prices = []
    for label, field in (("Market", "marketPrice"), ("Low", "lowPrice")):
        amount = _number(chosen.get(field))
        if amount and amount > 0:
            prices.append({"label": label, "amount": round(amount, 2), "currency": currency})
    return prices


def _json(raw: Any) -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


_CARD = (
    "SELECT id, cardmarket_id, variants_json, set_id, collector_number, rarity, name, language"
    " FROM cards WHERE id = ?"
)


def card_variants(card: sqlite3.Row | None) -> dict[str, Any]:
    """A card's finishes: TCGdex's, plus the reverse holos it leaves out."""
    return with_reverse(_json(card["variants_json"]), card) if card is not None else {}


def parse_tiers(text: str) -> list[tuple[float | None, int]]:
    """"2:604800,20:86400,*:3600" -> [(2.0, 604800), (20.0, 86400), (None, 3600)]."""
    tiers: list[tuple[float | None, int]] = []
    for part in (text or "").split(","):
        limit, _, seconds = part.strip().partition(":")
        try:
            window = int(seconds)
            bound = None if limit.strip() == "*" else float(limit)
        except ValueError:
            continue
        if window > 0:
            tiers.append((bound, window))
    tiers.sort(key=lambda tier: float("inf") if tier[0] is None else tier[0])
    return tiers


def tier_window(settings: Settings, trend: float | None, *, condition: bool = False) -> int | None:
    """Seconds a listing sample stays fresh for a card worth `trend` EUR.

    A condition listing worse than Near Mint uses the next cheaper tier.
    """
    if not settings.cardmarket_fresh_by_value or trend is None or trend <= 0:
        return None
    tiers = parse_tiers(settings.cardmarket_fresh_tiers)
    for index, (bound, window) in enumerate(tiers):
        if bound is None or trend < bound:
            return tiers[max(0, index - 1)][1] if condition else window
    return None


def is_reverse_holo_url(url: str | None) -> bool:
    """A listing URL filtered to reverse holo copies (Cardmarket's isReverseHolo=Y)."""
    from urllib.parse import parse_qs, urlparse

    values = parse_qs(urlparse(url or "").query).get(REVERSE_HOLO_FILTER) or []
    return any(value.upper() == "Y" for value in values)


def market_trend(market: dict[str, Any] | None, *, reverse: bool = False) -> float | None:
    if not market:
        return None
    for key in ("trend-holo",) if reverse else ("trend", "trend-holo"):
        value = _number(market.get(key))
        if value and value > 0:
            return value
    return None


def product_id_for_url(conn: sqlite3.Connection, url: str | None) -> int | None:
    """Cardmarket's product number for a listing URL.

    A card row carries the number of its main listing only. Its other
    listings (V2, V3: separate Cardmarket products, each with its own row in
    the price file) are known by URL; their number comes from a page a phone
    read, or from the stored address of the listing's own photo.
    """
    from app.cardmarket import listing_product_id, normalize_product_url

    if not url:
        return None
    product = normalize_product_url(url) or url
    row = conn.execute(
        "SELECT id, cardmarket_id FROM cards WHERE cardmarket_url = ? AND cardmarket_id IS NOT NULL LIMIT 1",
        (product,),
    ).fetchone()
    if row:
        return product_for(conn, row["id"], row["cardmarket_id"])
    try:
        seen = conn.execute(
            "SELECT product_id FROM cardmarket_page_products WHERE url = ?", (product,)
        ).fetchone()
    except sqlite3.Error:
        seen = None
    if seen:
        return int(seen["product_id"])
    try:
        listing = conn.execute(
            "SELECT product_id, listing_image_url FROM cardmarket_expansion_products WHERE url = ?",
            (product,),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    if listing is None:
        return None
    return int(listing["product_id"]) if listing["product_id"] else listing_product_id(
        listing["listing_image_url"]
    )


def trend_for_url(conn: sqlite3.Connection, url: str | None) -> float | None:
    """The Cardmarket trend of the product behind a listing URL, if on file."""
    if not url:
        return None
    market = guide_market(conn, product_id_for_url(conn, url))
    return market_trend(market, reverse=is_reverse_holo_url(url))


def guide_trend_for_url(conn: sqlite3.Connection, url: str | None) -> tuple[float | None, str | None]:
    """The price file's trend and its date for the product behind a listing URL."""
    if not url:
        return None, None
    market = guide_market(conn, product_id_for_url(conn, url))
    trend = market_trend(market, reverse=is_reverse_holo_url(url))
    return (trend, str(market.get("updated") or "") or None) if trend else (None, None)


def guide_trend_source_for_url(conn: sqlite3.Connection, url: str | None) -> str:
    """What the trend `guide_trend_for_url` gives is: the file's trend, or its
    7-day average."""
    if not url:
        return FILE_SOURCE
    market = guide_market(conn, product_id_for_url(conn, url))
    return file_source(market, reverse=is_reverse_holo_url(url))


def fresh_window(conn: sqlite3.Connection, url: str | None, *, trend: float | None = None) -> int:
    """How long a listing sample for this product stays fresh, in seconds."""
    from app.cardmarket_queue import fresh_seconds
    from app.config import get_settings

    settings = get_settings()
    if not settings.cardmarket_fresh_by_value:
        return fresh_seconds()
    from app.price_moves import is_condition_key

    try:
        value = trend if trend is not None else trend_for_url(conn, url)
        return tier_window(settings, value, condition=is_condition_key(url)) or fresh_seconds()
    except sqlite3.Error:
        return fresh_seconds()


def best_prices(conn: sqlite3.Connection, card_id: str, url: str | None) -> list[dict[str, Any]]:
    """The prices to show with one card, each tagged with its source."""
    from app.cardmarket_queue import _age_seconds

    card = conn.execute(_CARD, (card_id,)).fetchone()
    variants = card_variants(card)
    market = guide_market(conn, product_for(conn, card_id, card["cardmarket_id"]) if card else None)
    record = snapshot_record(conn, url) if url else None
    live = list((record or {}).get("prices") or [])
    observed = (record or {}).get("observed_at") or (record or {}).get("fetched_at")
    stale_live: list[dict[str, Any]] = []
    if live:
        age = _age_seconds(str(observed or ""))
        is_fresh = age is None or age <= fresh_window(conn, url, trend=market_trend(market))
        tagged = [
            {**price, "source": "live", "as_of": observed, "stale": not is_fresh} for price in live
        ]
        if is_fresh:
            return tagged
        stale_live = tagged

    if market:
        prices = prices_from_market(_swap_holo(market) if _holo_first(variants) else market)
        if prices:
            return _tag(prices, file_source(market, holo_first=_holo_first(variants)), market["updated"])

    stored = conn.execute(
        "SELECT cardmarket_json, tcgplayer_json, fetched_at FROM tcgdex_prices WHERE card_id = ?",
        (card_id,),
    ).fetchone()
    if stored:
        market = _json(stored["cardmarket_json"])
        if market:
            prices = prices_from_market(_swap_holo(market) if _holo_first(variants) else market)
            if prices:
                return _tag(prices, "tcgdex", market.get("updated") or stored["fetched_at"])
        block = _json(stored["tcgplayer_json"])
        if block:
            prices = _tcgplayer_prices(block, variants)
            if prices:
                return _tag(prices, "tcgplayer", block.get("updated") or stored["fetched_at"])
    return stale_live


def reverse_holo_prices(conn: sqlite3.Connection, card_id: str) -> list[dict[str, Any]]:
    """Cardmarket's reverse holo figures for a card that also has another finish."""
    card = conn.execute(_CARD, (card_id,)).fetchone()
    if card is None or not finishes(card_variants(card)):
        return []
    market = guide_market(conn, product_for(conn, card_id, card["cardmarket_id"]))
    if market:
        prices = prices_from_market(_reverse_only(market))
        if prices:
            return _tag(prices, file_source(market, reverse=True), market["updated"])
    stored = conn.execute(
        "SELECT cardmarket_json, fetched_at FROM tcgdex_prices WHERE card_id = ?", (card_id,)
    ).fetchone()
    market = _json(stored["cardmarket_json"]) if stored else {}
    if market:
        prices = prices_from_market(_reverse_only(market))
        if prices:
            return _tag(prices, "tcgdex", market.get("updated") or stored["fetched_at"])
    return []


def scan_finishes(conn: sqlite3.Connection, card_id: str) -> dict[str, Any]:
    """The finish choice for one card, which must never fail a scan."""
    try:
        card = conn.execute(_CARD, (card_id,)).fetchone()
        offered = finishes(card_variants(card))
        return {
            "finishes": offered,
            "reverse_holo_prices": reverse_holo_prices(conn, card_id) if offered else [],
        }
    except Exception:
        log.exception("scan finishes failed card=%s", card_id)
        return {"finishes": [], "reverse_holo_prices": []}


def scan_prices(conn: sqlite3.Connection, card_id: str, url: str | None) -> list[dict[str, Any]]:
    """best_prices for the scan path, which must never fail because of a price."""
    try:
        return best_prices(conn, card_id, url)
    except Exception:
        log.exception("scan prices failed card=%s", card_id)
        return []


_LISTING_FIELDS = (
    "url", "prices", "status", "observed_at", "sampled_offer_count", "freshness", "fresh_for_s",
    "guide_trend", "guide_trend_at", "guide_trend_source", "unlisted", "scraper_ready", "webview_enabled",
    "challenge_fallback_minutes", "helper_online", "helper_ready", "helper_paused",
)


def scan_listings(
    conn: sqlite3.Connection, urls: list[str | None], *, limit: int = 6
) -> list[dict[str, Any]]:
    """The stored listing reads for the products a scan answers with.

    Phones store a listing under the product URL plus its language and
    condition filters, so the bare URL a card carries finds nothing. Every
    stored sample of these products is returned, newest first, in the shape
    of GET /cardmarket/prices; the app keeps the one whose key is the card it
    shows. This saves the app a second request before it can show a listing
    price. A scan must never fail because of a price.
    """
    from app.cardmarket import normalize_product_url
    from app.cardmarket_queue import prices_payload

    try:
        products: list[str] = []
        for url in urls:
            product = normalize_product_url(url)
            if product and product not in products:
                products.append(product)
        if not products or limit <= 0:
            return []
        marks = ",".join("?" * len(products))
        rows = conn.execute(
            f"SELECT sample_key FROM cardmarket_snapshots WHERE url IN ({marks}) "
            "ORDER BY fetched_at DESC LIMIT ?",
            (*products, limit),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            payload = prices_payload(conn, str(row["sample_key"]))
            if payload.get("prices") or payload.get("unlisted"):
                out.append({key: payload.get(key) for key in _LISTING_FIELDS})
        return out
    except Exception:
        log.exception("scan listings failed")
        return []


def scan_listing_urls(response: Any) -> list[str | None]:
    """The product URLs of the cards a scan response shows first."""
    urls: list[str | None] = []
    review = getattr(response, "printing_review", None)
    cards = [*(getattr(review, "plausible_printings", None) or [])[:3],
             *(getattr(response, "suggestions", None) or [])[:1]]
    for card in cards:
        urls.append(getattr(card, "cardmarket_url", None))
        for variant in (getattr(card, "cardmarket_variants", None) or [])[:1]:
            urls.append(getattr(variant, "url", None))
    return urls


def tcgdex_ids(row: sqlite3.Row) -> tuple[str, str]:
    """(language, TCGdex card id) for a catalogue row."""
    language = str(row["language"] or "en").lower()
    return language, str(row["provider_id"] or row["id"]).split(":")[-1]


def refresh_tcgdex(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    catalog: sqlite3.Connection | None = None,
    sleep=time.sleep,
) -> int:
    """Fetch TCGdex pricing for cards the Cardmarket file does not cover.

    Cards never fetched go first, then the oldest fetch. The batch size keeps
    the job polite; it works through the catalogue over several nights.

    `catalog` is the connection scans read cards from. With the PlanetScale
    catalogue the cards live in an in-memory snapshot attached to that one
    connection, so a separate connection to the file sees only a few old rows.
    Candidates come from it; results are written on `conn`.
    """
    batch = max(0, int(settings.tcgdex_prices_batch))
    if batch == 0:
        return 0
    source = catalog if catalog is not None else conn
    cards = source.execute(
        "SELECT id, provider_id, language, cardmarket_id FROM cards WHERE id NOT LIKE 'extra-%'"
    ).fetchall()
    covered = {row[0] for row in conn.execute("SELECT id_product FROM cardmarket_guide")}
    fetched = {row[0]: row[1] for row in conn.execute("SELECT card_id, fetched_at FROM tcgdex_prices")}
    missing = [row for row in cards if row["cardmarket_id"] is None or int(row["cardmarket_id"]) not in covered]
    missing.sort(key=lambda row: (row["id"] in fetched, fetched.get(row["id"]) or ""))
    rows = missing[:batch]
    done = 0
    with httpx.Client(timeout=15) as client:
        for row in rows:
            language, tcgdex_id = tcgdex_ids(row)
            try:
                response = client.get(f"{settings.tcgdex_base_url}/{language}/cards/{tcgdex_id}")
                if response.status_code == 404:
                    pricing: dict[str, Any] = {}
                else:
                    response.raise_for_status()
                    body = response.json()
                    pricing = body.get("pricing") if isinstance(body, dict) else {}
            except (httpx.HTTPError, ValueError) as exc:
                log.info("tcgdex price failed card=%s error=%s", row["id"], type(exc).__name__)
                continue
            pricing = pricing if isinstance(pricing, dict) else {}
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO tcgdex_prices (card_id, cardmarket_json, tcgplayer_json, fetched_at) "
                    "VALUES (?, ?, ?, ?)",
                    (
                        row["id"],
                        json.dumps(pricing.get("cardmarket") or {}),
                        json.dumps(pricing.get("tcgplayer") or {}),
                        _now(),
                    ),
                )
            done += 1
            sleep(max(0.0, float(settings.tcgdex_prices_gap_s)))
    log.info("tcgdex prices refreshed cards=%s", done)
    return done


def _refresh_set_eras(conn: sqlite3.Connection, catalog: sqlite3.Connection | None) -> None:
    """Store every set's era (app.set_eras). A failure keeps the stored ones."""
    try:
        from app.set_eras import refresh_set_eras

        refresh_set_eras(conn, catalog=catalog)
    except Exception as exc:
        log.info("set eras failed error=%s", type(exc).__name__)


def refresh_all(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    catalog: sqlite3.Connection | None = None,
    history: Any = None,
) -> None:
    """One nightly pass. A failed source leaves the older data in place.

    The pass also runs once at every server start. Set eras come first, from
    stored data only, then the set totals: one quick request per language,
    and cards show them at once.
    """
    _refresh_set_eras(conn, catalog)
    try:
        from app.set_totals import refresh_set_totals

        refresh_set_totals(conn, settings, catalog=catalog)
    except Exception as exc:
        log.info("set totals failed error=%s", type(exc).__name__)
    if settings.price_guide_enabled:
        try:
            refresh_guide(conn, settings, history)
        except Exception as exc:
            log.info("price guide failed error=%s", type(exc).__name__)
        # The phone's offline price file, from whichever guide is now stored.
        from app.phone_prices import refresh as refresh_phone_prices

        refresh_phone_prices(catalog if catalog is not None else conn, settings)
    if settings.tcgdex_prices_enabled:
        try:
            refresh_tcgdex(conn, settings, catalog=catalog)
        except Exception as exc:
            log.info("tcgdex prices failed error=%s", type(exc).__name__)
    try:
        from app.set_totals import refresh_set_releases

        refresh_set_releases(conn, settings, catalog=catalog)
    except Exception as exc:
        log.info("set releases failed error=%s", type(exc).__name__)
    _refresh_set_eras(conn, catalog)


def refresh_all_on_own_connection(settings: Settings, catalog: sqlite3.Connection | None = None) -> None:
    """Run the pass on a connection of its own, so a large import never shares
    a transaction with the requests that read prices. `catalog` is only read,
    to choose which cards need TCGdex prices."""
    from app.db import connect

    conn = connect(settings.catalog_sqlite)
    history = None
    owned = False
    url = settings.portfolio_database_url.get_secret_value().strip()
    try:
        if url:
            from app.portfolio_db import connect_portfolio

            history = connect_portfolio(url)
            owned = True
        else:
            history = conn
    except Exception as exc:
        log.info("price history database unavailable error=%s", type(exc).__name__)
    try:
        refresh_all(conn, settings, catalog=catalog, history=history)
    finally:
        if owned and history is not None:
            history.close()
        conn.close()
