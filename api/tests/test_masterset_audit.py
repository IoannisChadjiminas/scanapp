"""The masterset audit's counting and the reviewed masterset rules."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import masterset_audit as audit  # noqa: E402

OWN = "https://www.cardmarket.com/en/Pokemon/Products/Singles/X/Card-V1-X001"


def _card(number, finishes=("normal", "reverse"), versions=(), total=2, first_edition=False):
    return {
        "collector_number": number, "set_total": total, "finishes": list(finishes),
        "variants": {"normal": True, "reverse": "reverse" in finishes, "firstEdition": first_edition},
        "cardmarket_url": OWN,
        "cardmarket_variants": [{"url": OWN, "label": "Normal"}, *({"url": f"u{i}", "label": label}
                                                                  for i, label in enumerate(versions))],
    }


def test_levels_count_numbers_finishes_patterns_and_editions():
    cards = [
        _card("1", versions=("Poké Ball", "Master Ball", "Set logo stamp")),
        _card("2", first_edition=True),
        _card("3", finishes=(), versions=("World Championships 2004 deck (Kevin Nguyen)",)),
    ]
    row = audit.audit_set({"language": "en", "set_id": "x", "set_name": "X"}, cards)
    # Base: numbers up to the printed total. Full: every card.
    assert (row["base"], row["full"]) == (2, 3)
    # Master: 2 + 2 + 1 finish slots, 2 ball patterns, 1 first edition; stamps and decks are not slots.
    assert row["master"] == 8
    assert (row["extra"], row["excluded"]) == (1, 1)


def test_labels_nobody_has_named_are_never_slots():
    reviewed = audit._label_classes(audit.load_rules())
    assert audit.classify("Palkia (V2-PAR040)", False, reviewed) == "unnamed"
    assert audit.classify("Nest Ball (Nest-Ball-V2-PRSVI-181)", False, reviewed) == "unnamed"
    assert audit.classify("Southeast Asia promo", False, reviewed) == "extra"
    assert audit.classify("Poké Ball pattern", True, reviewed) == "ball"
    assert audit.classify("Shadowless", False, reviewed) == "edition"


def test_the_rules_file():
    rules = audit.load_rules()
    assert {r["rule"] for r in rules} <= {"companion", "label", "unnamed_listing", "master_unavailable", "master_reviewed",
                                         "base_every_number"}
    companions = audit._companions(rules)
    assert companions[("en", "swsh12.5")] == ["swsh12.5gg"]
    # A companion is never a main set of its own.
    assert not {c for cs in companions.values() for c in cs} & {s for _, s in companions}
    assert all(r["date"] for r in rules)
