"""Masterset checklists: which slots a set offers at each level.

One implementation of the counting rules, shared by the `GET /sets/{language}/
{set_id}/checklist` route and `api/scripts/masterset_audit.py`. It reads cards
in the shape `GET /cards?versions=true` returns (`collector_number`,
`set_total`, `variants`, `finishes`, `cardmarket_url`, `cardmarket_variants`),
so the audit can run on a cached API response and the route on the catalogue.

Levels (the app's docs/masterset-plan.md):
  base    numbered cards up to the printed total
  full    every card of the set, plus its companion sets (galleries, vaults)
  master  one slot per finish, plus ball patterns and editions

Stamps, promos, jumbo and oversized cards, Vivillon wing patterns and unnamed
listings are Extras: slots with `option: extras`, never counted. World
Championship decks and misprints are never slots. Growing promo sets
(`base_every_number` in masterset_rules.csv) count every number in Base.
"""
from __future__ import annotations

import collections
import csv
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable

RULES = Path(__file__).with_name("masterset_rules.csv")

# Languages that offer mastersets (owner's decision, 7 December 2026).
LANGUAGES = ("en", "ja")

# Version labels, matched case-insensitively against a listing's label.
BALL = re.compile(
    r"^(poké ?ball|master ball|energy|love ball|dusk ball|quick ball|friend ball|team rocket)"
    r"( pattern)?$", re.I)
EDITION = re.compile(r"^(1st edition|shadowless|unlimited)$", re.I)
EXCLUDED = re.compile(r"world championships|misprint|error", re.I)
EXTRA = re.compile(
    r"stamp|staff|prerelease|cosmos|non-holo|holo|league|calendar|box|collection|tinsel|"
    r"cracked ice|lenticular|gold|thank you|deck|oversized|jumbo", re.I)
PLAIN = re.compile(r"^(normal|holo|reverse holo|)$", re.I)
UNNAMED = re.compile(r"\((?:[A-Za-z0-9]+-)+[A-Za-z0-9]+\)$")


def classify(label: str, pattern: bool, reviewed: dict[str, str] | None = None) -> str:
    text = label.strip()
    if reviewed and text.lower() in reviewed:
        return reviewed[text.lower()]
    if UNNAMED.search(text):
        return "unnamed"
    if PLAIN.match(text):
        return "plain"
    if BALL.match(text):
        return "ball"
    if EDITION.match(text):
        return "edition"
    if EXCLUDED.search(text):
        return "excluded"
    if EXTRA.search(text):
        return "extra"
    return "ball" if pattern else "unknown"


# --- reviewed rules ---------------------------------------------------------

def load_rules(path: Path = RULES) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def companions(rules: list[dict[str, str]]) -> dict[tuple[str, str], list[str]]:
    found: dict[tuple[str, str], list[str]] = {}
    for rule in rules:
        if rule["rule"] == "companion":
            found.setdefault((rule["language"], rule["set_id"]), []).append(rule["value"])
    return found


def label_classes(rules: list[dict[str, str]]) -> dict[str, str]:
    return {r["value"].split(":", 1)[1].lower(): r["value"].split(":", 1)[0]
            for r in rules if r["rule"] == "label"}


def master_flags(rules: list[dict[str, str]], language: str, set_id: str) -> tuple[bool, bool]:
    """(unavailable, reviewed) for a set."""
    flags = {r["rule"] for r in rules
             if r["rule"].startswith("master_") and (r["language"], r["set_id"]) == (language, set_id)}
    return "master_unavailable" in flags, "master_reviewed" in flags


def every_number(rules: list[dict[str, str]], language: str, set_id: str) -> bool:
    """A promo set that keeps growing: Base is every number, whatever total
    the catalogue's cards carry (it goes stale with each new promo)."""
    return any(r["rule"] == "base_every_number" and (r["language"], r["set_id"]) == (language, set_id)
               for r in rules)


# --- one card ---------------------------------------------------------------

def slug(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-") or "other"


def _pattern_codes() -> dict[str, str]:
    from app.pattern_products import LABELS
    return {label.lower(): code for code, label in LABELS.items()}


def pattern_code(label: str) -> str:
    """`pokeball`, `masterball`, `team-rocket`...: the pattern CSV's own code."""
    text = re.sub(r" pattern$", "", label.strip(), flags=re.I).lower()
    return _pattern_codes().get(text) or slug(text)


def numbered(number: str) -> int | None:
    return int(number) if number.isdigit() else None


def finish_keys(card: dict) -> list[str | None]:
    """The card's own slots: one per offered finish, else one for its single
    finish; `[None]` when the catalogue has no finish data for it."""
    finishes = list(card.get("finishes") or [])
    if finishes:
        return finishes
    variants = card.get("variants") or {}
    for key in ("normal", "holo", "reverse"):
        if variants.get(key):
            return [key]
    return [None]


def has_finish_data(card: dict) -> bool:
    variants = card.get("variants") or {}
    return any(variants.get(k) for k in ("normal", "holo", "reverse"))


def classified_versions(card: dict, reviewed: dict[str, str] | None = None) -> list[dict]:
    """The card's listings beyond its own, each with its class (`ball`,
    `edition`, `extra`, `excluded`, `plain`, `unnamed`, `unknown`).

    1st Edition is a filter on the card's own listing (variants.firstEdition),
    not a product of its own, unless a listing is named so.
    """
    found: list[dict] = []
    variants = card.get("variants") or {}
    own = card.get("cardmarket_url")
    versions = card.get("cardmarket_variants") or []
    if variants.get("firstEdition") and not any(
            (v.get("label") or "").lower() == "1st edition" for v in versions):
        found.append({"kind": "edition", "label": "1st Edition", "flag": True, "trend": None, "url": None})
    seen_own = False
    for version in versions:
        if version.get("url") == own and not seen_own:
            seen_own = True
            continue
        label = version.get("label") or ""
        found.append({
            "kind": classify(label, bool(version.get("pattern")), reviewed),
            "label": label, "flag": False, "trend": version.get("trend"),
            "url": version.get("url"),
        })
    return found


def own_trend(card: dict) -> float | None:
    for price in card.get("cardmarket_prices") or []:
        if str(price.get("label")).lower() == "trend" and price.get("amount") is not None:
            return price["amount"]
    return None


def reverse_trend(card: dict) -> float | None:
    for price in card.get("reverse_holo_prices") or []:
        if str(price.get("label")).lower() == "trend" and price.get("amount") is not None:
            return price["amount"]
    return None


# --- one set ----------------------------------------------------------------

def printed_total(cards: Iterable[dict]) -> int | None:
    totals = collections.Counter(c.get("set_total") for c in cards if c.get("set_total"))
    return totals.most_common(1)[0][0] if totals else None


def audit_counts(
    cards: list[dict], reviewed: dict[str, str] | None = None, all_numbers: bool = False,
) -> dict[str, Any]:
    """Slot counts of one set's own cards (no companions). `all_numbers`: Base
    is every card (see `every_number`)."""
    printed = None if all_numbers else printed_total(cards)
    base = full = finish_slots = unknown_finish = reverse = 0
    kinds: collections.Counter[str] = collections.Counter()
    unknown_labels: collections.Counter[str] = collections.Counter()
    labels: collections.Counter[tuple[str, str]] = collections.Counter()
    for card in cards:
        full += 1
        number = numbered(card.get("collector_number") or "")
        if all_numbers or (printed and number is not None and number <= printed):
            base += 1
        if not has_finish_data(card):
            unknown_finish += 1
        finishes = card.get("finishes") or []
        finish_slots += max(1, len(finishes))
        reverse += "reverse" in finishes
        for version in classified_versions(card, reviewed):
            kinds[version["kind"]] += 1
            labels[(version["kind"], version["label"] + (" (flag)" if version["flag"] else ""))] += 1
            if version["kind"] == "unknown":
                unknown_labels[version["label"]] += 1
    return {
        "printed_total": printed, "base": base, "full": full,
        "master": finish_slots + kinds["ball"] + kinds["edition"], "reverse": reverse,
        "unknown_finish": unknown_finish, "ball": kinds["ball"], "edition": kinds["edition"],
        "extra": kinds["extra"], "excluded": kinds["excluded"], "plain_listings": kinds["plain"],
        "unknown_versions": kinds["unknown"], "unnamed_versions": kinds["unnamed"],
        "unknown_labels": dict(unknown_labels), "labels": {f"{k}|{l}": n for (k, l), n in labels.items()},
    }


FINISH_LABELS = {"normal": "Normal", "holo": "Holo", "reverse": "Reverse holo"}
GALLERY_PREFIXES = {
    "RC": "Radiant Collection", "TG": "Trainer Gallery", "GG": "Galarian Gallery",
    "SV": "Shiny Vault", "CC": "Classic Collection",
}


def _order(number: str) -> tuple:
    digits = numbered(number)
    if digits is not None:
        return (0, "", digits, number)
    match = re.match(r"^(\D*)(\d+)", number)
    return (1, match[1], int(match[2]), number) if match else (2, number, 0, number)


def _section(number: str, printed: int | None, companion: str | None) -> str:
    if companion:
        return companion
    digits = numbered(number)
    if digits is not None:
        return "Secret rares" if printed and digits > printed else "Main set"
    prefix = re.match(r"^\D*", number)[0].upper()
    return GALLERY_PREFIXES.get(prefix, "Other")


def _unique(key: str, used: set[str]) -> str:
    candidate, n = key, 1
    while candidate in used:
        n += 1
        candidate = f"{key}-{n}"
    used.add(candidate)
    return candidate


def master_available(rules: list[dict[str, str]], language: str, set_id: str, cards: Iterable[dict]) -> bool:
    """Whether a set offers Master; `cards` are all its cards and its companions'."""
    unavailable, marked = master_flags(rules, language, set_id)
    return (all(has_finish_data(c) for c in cards) and not unavailable
            and (language != "ja" or marked))


def build_checklist(
    meta: dict, cards: list[dict], companion_sets: list[tuple[dict, list[dict]]],
    rules: list[dict[str, str]], master_ok: bool | None = None,
) -> dict[str, Any]:
    """The checklist body for one set (without `revision`). `master_ok` is for
    a caller that passes only some of the set's cards (app/custom_sets.py)."""
    reviewed = label_classes(rules)
    language, set_id = meta["language"], meta["set_id"]
    all_numbers = every_number(rules, language, set_id)
    printed = None if all_numbers else printed_total(cards)
    everything = [*cards, *(c for _, group in companion_sets for c in group)]
    if master_ok is None:
        master_ok = master_available(rules, language, set_id, everything)
    groups = [(None, card) for card in cards]
    groups += [(info["set_name"], card) for info, group in companion_sets for card in group]
    slots: list[dict] = []
    for companion, card in sorted(groups, key=lambda g: (g[0] is not None, g[0] or "", _order(g[1].get("collector_number") or ""))):
        number = card.get("collector_number") or ""
        digits = numbered(number)
        in_base = companion is None and (
            all_numbers or (printed is not None and digits is not None and digits <= printed))
        edition_slots = [v for v in classified_versions(card, reviewed) if v["kind"] == "edition"]
        base = {
            "card_id": card["id"], "number": number, "name": card.get("name") or "",
            "rarity": card.get("rarity") or "", "image_url": card.get("image_url"),
            "section": _section(number, printed, companion),
        }
        used: set[str] = set()
        for index, finish in enumerate(finish_keys(card)):
            if index and not master_ok:
                continue
            price = reverse_trend(card) if finish == "reverse" else own_trend(card)
            label = FINISH_LABELS.get(finish or "", "")
            if index == 0 and edition_slots and finish:
                label = f"{label} (Unlimited)"
            levels = (["base"] if in_base else []) + ["full"] if index == 0 else []
            slots.append({
                **base, "version": _unique(finish, used) if finish else None, "label": label,
                "price": price, "levels": levels + (["master"] if master_ok else []), "option": None,
                "listing_url": card.get("cardmarket_url"),
            })
        for version in classified_versions(card, reviewed):
            kind = version["kind"]
            if kind in ("excluded", "plain"):
                continue
            if kind == "ball":
                key, option = "pattern:" + pattern_code(version["label"]), "ball_patterns"
            elif kind == "edition":
                key, option = slug(version["label"]).replace("1st-edition", "1st"), "editions"
            else:
                key, option = "extra:" + slug(version["label"]), "extras"
            if option != "extras" and not master_ok:
                continue
            slots.append({
                **base, "version": _unique(key, used), "label": version["label"],
                "price": version["trend"], "levels": ["master"] if option != "extras" else [],
                "option": option,
                "listing_url": version.get("url"),
            })
    counts = collections.Counter(level for slot in slots for level in slot["levels"])
    options = []
    for option, label, default in (
        ("ball_patterns", "Ball patterns", True), ("editions", "Editions", True), ("extras", "Extras", False),
    ):
        total = sum(1 for slot in slots if slot["option"] == option)
        if total:
            options.append({"id": option, "label": label, "default": default, "slots": total})
    return {
        "set": {
            "language": language, "set_id": set_id, "name": meta["set_name"],
            "release_date": meta.get("release_date"), "era": meta.get("era"),
        },
        "companions": [{"set_id": info["set_id"], "name": info["set_name"]} for info, _ in companion_sets],
        "printed_total": printed,
        "levels": {
            "base": counts["base"] if printed or all_numbers else None,
            "full": counts["full"],
            "master": counts["master"] if master_ok else None,
        },
        "options": options,
        "slots": slots,
    }


def revision(body: dict[str, Any]) -> str:
    """A stable hash of the checklist's content."""
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()[:16]
