"""Custom set checklists: slots from a rule across sets (the app's
docs/custom-sets-plan.md): a Pokémon, a rarity, an artist or a trainer.

Each card's slots are built by masterset.build_checklist from its own set's
rules, so version keys, classification and Extras are those of the set's
masterset checklist. The differences:

- the levels are `full` and `master`; there is no `base`;
- a slot's `section` is its set id, and `sets` lists those sets, newest first;
- a card whose set offers no Master still counts once at `master`, with the
  slot it has at `full`.
"""
from __future__ import annotations

import collections
import json
import re
from typing import Any, Iterable

from app import masterset, species
from app.card_images import display_image_url
from app.reverse_holos import with_reverse
from app.routes.cards import _LISTED_ONCE, _PHYSICAL, _RELEASES
from app.routes.masterset import card_of

KINDS = ("pokemon", "rarity", "artist", "trainer")
LIMIT = 2000
_RARITY = "LOWER(TRIM(cards.rarity))"
_ARTIST = "LOWER(TRIM(cards.illustrator))"


class TooLarge(Exception):
    pass


def _rows(catalog, language: str, where: str = "1", params: Iterable = ()) -> list:  # noqa: ANN001
    return catalog.execute(
        f"SELECT cards.*, set_releases.release_date, set_releases.era FROM cards{_RELEASES}"
        f" WHERE cards.language = ? AND {_PHYSICAL} AND {_LISTED_ONCE} AND ({where})"
        " ORDER BY set_releases.release_date IS NULL, set_releases.release_date DESC, cards.set_id,"
        " CAST(cards.collector_number AS INTEGER), cards.collector_number, cards.id",
        (language, *params),
    ).fetchall()


# --- trainers ---------------------------------------------------------------

def _plain(name: str | None) -> str:
    return (name or "").replace("’", "'").strip()


def trainer_keys(name: str | None, language: str) -> set[str]:
    """The trainers a card is named after: the whole name ("Iono"), an owner
    ("Iono's Voltorb") or the person in brackets ("... (Professor Oak)")."""
    text = _plain(name).casefold()
    keys = {text}
    owner = re.match(r"^(.+?)の" if language == "ja" else r"^(.+?)'s ", text)
    if owner:
        keys.add(owner[1])
    bracket = re.search(r"\(([^()]+)\)$", text)
    if bracket:
        keys.add(bracket[1].strip())
    return keys - {""}


def _owner(name: str, language: str) -> str | None:
    """The owner printed before a Pokémon: only real trainers have Pokémon, so
    these are the trainers the picker offers."""
    match = re.match(r"^(.+?)(の)(.+)$" if language == "ja" else r"^(.+?)('s )(.+)$", _plain(name))
    if not match:
        return None
    rest = species.normalize(match[3])
    # "なみのりピカチュウ" is surfing, not なみ's: the Pokémon must come first.
    if language == "ja" and not any(rest.startswith(species.normalize(n["ja"])) for n in species.names().values()):
        return None
    # "_____'s Pikachu" leaves the name blank for the player's own.
    named = any(c.isalpha() for c in match[1])
    return match[1] if named and species.match_name(rest) else None


# --- one rule ---------------------------------------------------------------

def select(catalog, language: str, kind: str, value: str, era: str | None, shared: bool):  # noqa: ANN001
    """(canonical value, display name, the rule's card rows); no rows = unknown."""
    wanted = value.strip()
    if kind == "pokemon":
        number = int(wanted) if wanted.isascii() and wanted.isdigit() else 0
        if number not in species.names():
            return wanted, "", []
        where = "EXISTS (SELECT 1 FROM json_each(cards.species) WHERE json_each.value = ?)"
        if not shared:
            where += " AND json_array_length(cards.species) = 1"
        return str(number), species.names()[number][language], _rows(catalog, language, where, (number,))
    if kind == "rarity":
        if wanted.lower() in ("", "none", "null"):
            return wanted, "", []
        where, params = f"{_RARITY} = LOWER(?)", [wanted]
        if era:
            where += " AND set_releases.era = ?"
            params.append(era)
        rows = _rows(catalog, language, where, params)
        name = min((row["rarity"].strip() for row in rows), default="")
        return name.lower(), name, rows
    if kind == "artist":
        rows = _rows(catalog, language, f"{_ARTIST} = LOWER(?)", (wanted,)) if wanted else []
        name = min((row["illustrator"].strip() for row in rows), default="")
        return name, name, rows
    key = _plain(wanted).casefold()
    rows = [row for row in _rows(catalog, language) if key in trainer_keys(row["name"], language)] if key else []
    owners = (_owner(row["name"], language) or _plain(row["name"]) for row in rows)
    name = next((found for found in owners if found.casefold() == key), _plain(wanted))
    return name, name, rows


def _master_sets(catalog, language: str, set_ids: Iterable[str], known: dict, rules: list) -> dict[str, bool]:
    """Whether each set offers Master, judged as its masterset checklist does:
    on all its cards with its companions'."""
    companions = {main: [c for c in group if c in known]
                  for (lang, main), group in masterset.companions(rules).items() if lang == language}
    mains = {c: main for main, group in companions.items() for c in group}
    found: dict[str, bool] = {}
    for set_id in set_ids:
        main = mains.get(set_id, set_id)
        group = [main, *companions.get(main, [])]
        marks = ",".join("?" for _ in group)
        cards = [
            {"variants": with_reverse(json.loads(row["variants_json"] or "{}"), row)}
            for row in _rows(catalog, language, f"cards.set_id IN ({marks})", group)
        ]
        found[set_id] = masterset.master_available(rules, language, main, cards)
    return found


def build(
    catalog, known: dict[str, dict], rules: list, language: str, kind: str, value: str,  # noqa: ANN001
    era: str | None = None, shared: bool = True,
) -> dict[str, Any] | None:
    """The checklist body without `revision`; None when the rule has no card.
    `known` is the language's set list, newest first, as `GET /sets` gives it.
    """
    value, name, rows = select(catalog, language, kind, value, era, shared)
    by_set: dict[str, list] = collections.defaultdict(list)
    for row in rows:
        if row["set_id"] in known:
            by_set[row["set_id"]].append(row)
    total = sum(map(len, by_set.values()))
    if not total:
        return None
    # Every card is at least one counted slot.
    if total > LIMIT:
        raise TooLarge
    offers = _master_sets(catalog, language, by_set, known, rules)
    slots: list[dict] = []
    sets: list[dict] = []
    counted = 0
    for set_id, meta in known.items():
        if set_id not in by_set:
            continue
        cards = [card_of(catalog, row) for row in by_set[set_id]]
        part = masterset.build_checklist(meta, cards, [], rules, master_ok=offers[set_id])
        for slot in part["slots"]:
            levels = [level for level in slot["levels"] if level != "base"]
            if not offers[set_id] and "full" in levels:
                levels.append("master")
            slot["levels"], slot["section"] = levels, set_id
            counted += bool(levels)
        if counted > LIMIT:
            raise TooLarge
        slots += part["slots"]
        sets.append({
            "set_id": set_id, "name": meta["set_name"], "view_title": meta.get("set_view_title"),
            "release_date": meta.get("release_date"), "era": meta.get("era"),
            "master": offers[set_id], "cards": len(cards),
        })
    counts = collections.Counter(level for slot in slots for level in slot["levels"])
    options = []
    for option, label, default in (
        ("ball_patterns", "Ball patterns", True), ("editions", "Editions", True), ("extras", "Extras", False),
    ):
        found = sum(1 for slot in slots if slot["option"] == option)
        if found:
            options.append({"id": option, "label": label, "default": default, "slots": found})
    return {
        "rule": {
            "language": language, "kind": kind, "value": value, "name": name,
            "era": era if kind == "rarity" else None, "shared": shared if kind == "pokemon" else None,
        },
        "levels": {"full": counts["full"], "master": counts["master"]},
        "options": options,
        "sets": sets,
        "slots": slots,
    }


# --- the pickers' lists -----------------------------------------------------

def species_list(catalog, language: str) -> list[dict]:  # noqa: ANN001
    """Every Pokémon with a card: number, name, card count and the art of its
    newest card, preferring a card that shows it alone."""
    counts: collections.Counter[int] = collections.Counter()
    alone: dict[int, list] = collections.defaultdict(list)
    shared: dict[int, list] = collections.defaultdict(list)
    for row in _rows(catalog, language, "cards.species IS NOT NULL"):  # newest first
        numbers = json.loads(row["species"])
        counts.update(numbers)
        for number in numbers:
            (alone if len(numbers) == 1 else shared)[number].append(row)
    found = []
    for number in sorted(counts):
        urls = (display_image_url(row, catalog) for row in [*alone[number], *shared[number]])
        found.append({
            "number": number, "name": species.names()[number][language], "cards": counts[number],
            "image_url": next((url for url in urls if url), None),
        })
    return found


def rarity_list(catalog, language: str) -> list[dict]:  # noqa: ANN001
    found: dict[str, dict] = {}
    for row in _rows(catalog, language, f"cards.rarity IS NOT NULL AND {_RARITY} NOT IN ('', 'none', 'null')"):
        label = row["rarity"].strip()
        item = found.setdefault(label.lower(), {"label": label, "eras": collections.Counter()})
        item["label"] = min(item["label"], label)
        item["eras"][row["era"] or "other"] += 1
    from app.set_eras import ERAS

    return [
        {"value": value, "label": item["label"], "cards": sum(item["eras"].values()),
         "eras": [{"era": era, "cards": item["eras"][era]} for era in ERAS if item["eras"][era]]}
        for value, item in sorted(found.items())
    ]


def artist_list(catalog, language: str) -> list[dict]:  # noqa: ANN001
    rows = catalog.execute(
        f"SELECT MIN(TRIM(cards.illustrator)) AS name, COUNT(*) AS cards FROM cards"
        f" WHERE cards.language = ? AND {_PHYSICAL} AND {_LISTED_ONCE} AND TRIM(COALESCE(cards.illustrator, '')) <> ''"
        f" GROUP BY {_ARTIST} ORDER BY {_ARTIST}",
        (language,),
    ).fetchall()
    return [{"value": row["name"], "name": row["name"], "cards": row["cards"]} for row in rows]


def trainer_list(catalog, language: str) -> list[dict]:  # noqa: ANN001
    rows = _rows(catalog, language)
    owners: dict[str, str] = {}
    for row in rows:
        if row["species"] and (owner := _owner(row["name"], language)):
            owners[owner.casefold()] = min(owner, owners.get(owner.casefold(), owner))
    counts = collections.Counter(
        key for row in rows for key in trainer_keys(row["name"], language) if key in owners)
    return [{"value": owners[key], "name": owners[key], "cards": counts[key]} for key in sorted(owners)]
