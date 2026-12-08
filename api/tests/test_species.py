"""app/species.py: the Pokédex numbers a Pokémon card shows."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from app import species
from app.db import connect, init_catalog
from bootstrap.catalogue import upsert_card

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import species_audit  # noqa: E402


@pytest.fixture(autouse=True)
def _no_snapshot(monkeypatch):
    """Names are what these tests check, not TCGdex's snapshot."""
    monkeypatch.setattr(species, "tcgdex_snapshot", lambda: {})


def card(name, *, category="Pokemon", language="en", card_id="en:x-1", **more):
    return {"id": card_id, "name": name, "category": category, "language": language, **more}


@pytest.mark.parametrize("name", [
    "Charizard", "Charizard ex", "Charizard V", "Charizard VMAX", "Charizard VSTAR", "Charizard GX",
    "Charizard-EX", "Charizard G LV.X", "Mega Charizard X ex", "M Charizard EX", "Dark Charizard",
    "Blaine's Charizard", "Lance's Charizard V", "Shining Charizard", "Radiant Charizard",
    "Special Delivery Charizard", "Charizard δ", "Charizard ☆ δ",
])
def test_every_english_charizard_name(name):
    assert species.resolve(card(name)) == [6]


@pytest.mark.parametrize("name", [
    "Pikachu", "Pikachu ex", "Pikachu V", "Pikachu VMAX", "Flying Pikachu VMAX", "Surfing Pikachu V",
    "Ash's Pikachu", "Pikachu Libre", "Pikachu δ", "Pikachu ☆", "Pikachu with Grey Felt Hat",
    "_____'s Pikachu", "Pikachu M LV.X", "Pikachu LEGEND", "Detective Pikachu", "Cosplay Pikachu",
])
def test_every_pikachu_name(name):
    assert species.resolve(card(name)) == [25]


@pytest.mark.parametrize("name, numbers", [
    ("Reshiram & Charizard GX", [6, 643]),
    ("Charizard & Braixen GX", [6, 654]),
    ("Pikachu & Zekrom-GX", [25, 644]),
    ("Arceus & Dialga & Palkia GX", [483, 484, 493]),
    ("Nidoran♀", [29]), ("Nidoran ♀", [29]), ("Nidoran ♂ δ", [32]), ("Nidoran F", [29]),
    ("Unown", [201]), ("Unown [A]", [201]), ("Unown ?", [201]),
    ("Mr. Mime", [122]), ("Galarian Mr. Rime", [866]), ("Mime Jr.", [439]), ("Type: Null", [772]),
    ("Farfetch’d", [83]), ("Galarian Sirfetch'd V", [865]), ("Porygon-Z", [474]), ("Porygon2", [233]),
    ("Porygon", [137]), ("Mew ex", [151]), ("Mewtwo ex", [150]), ("Flabebe", [669]), ("Ho-Oh ex", [250]),
    ("MCharizard EX", [6]), ("Alolan Vulpix", [37]), ("Hisuian Zoroark VSTAR", [571]), ("Iron Valiant ex", [1006]),
])
def test_names(name, numbers):
    assert species.resolve(card(name)) == numbers


@pytest.mark.parametrize("name, numbers", [
    ("リザードン", [6]), ("リザードンex", [6]), ("メガリザードンＸex", [6]), ("かがやくリザードン", [6]),
    ("わるいリザードン", [6]), ("レシラム＆リザードンGX", [6, 643]), ("ミュウツーGX", [150]), ("ミュウVMAX", [151]),
    ("ロケット団のニャース", [52]), ("なみのりピカチュウV", [25]), ("ポリゴンＺ", [474]), ("ニドラン♀", [29]),
])
def test_japanese_names(name, numbers):
    assert species.resolve(card(name, language="ja", card_id="ja:x-1")) == numbers


def test_japanese_card_falls_back_to_its_english_title():
    # An English-only name, and a machine transliteration of Machamp.
    assert species.resolve(card("Ho-Oh ex", language="ja")) == [250]
    assert species.resolve(card("マチャンプ", language="ja", view_title="Machamp")) == [68]


def test_a_misspelt_japanese_name_is_not_read_as_a_shorter_species():
    assert species.match_name("カブトップス") == []
    assert species.resolve(card("カブトップス", language="ja", view_title="Kabutops")) == [141]


def test_only_pokemon_cards_get_a_species():
    assert species.resolve(card("Charizard Spirit Link", category="Trainer")) == []
    assert species.resolve(card("Charizard", category=None)) == []
    assert species.resolve(card("Pikachu", language="zh-tw")) == []
    assert species.resolve(card("Buried Fossil")) == []


def test_a_reviewed_card_without_a_category_is_a_pokemon(monkeypatch):
    monkeypatch.setattr(species, "uncategorised_pokemon", lambda: frozenset({"en:x-1", "en:x-2"}))
    assert species.resolve(card("Pikachu", category=None)) == [25]
    assert species.resolve(card("Pikachu", category="")) == [25]
    # A category the catalogue does hold is believed.
    assert species.resolve(card("Pikachu", category="Trainer", card_id="en:x-2")) == []
    assert species.resolve(card("Pikachu", category=None, card_id="en:x-3")) == []


def test_tcgdex_dex_id_wins_over_the_name_and_overrides_win_over_both(monkeypatch):
    stored = card("Charizard", tcgdex_dex_ids="[643, 6]")
    assert species.resolve(stored) == [6, 643]
    monkeypatch.setattr(species, "tcgdex_snapshot", lambda: {"en:x-1": [25]})
    assert species.resolve(card("Charizard")) == [25]
    monkeypatch.setattr(species, "_overrides", lambda: ({}, {"en:x-1": [7]}))
    assert species.resolve(stored) == [7]


def test_the_reviewed_files():
    assert sorted(species.names()) == list(range(1, 1026))
    assert species.names()[6] == {"en": "Charizard", "ja": "リザードン"}
    assert {r["rule"] for r in species.load_overrides()} <= species.OVERRIDE_RULES


def test_the_import_keeps_dex_ids_and_apply_fills_species(tmp_path):
    conn = connect(tmp_path / "catalog.sqlite")
    init_catalog(conn)
    fields = dict(set_id="x", set_name="X", language="en", rarity=None, illustrator=None, variants_json="{}",
                  image_path=None, has_image=0, cardmarket_id=None, cardmarket_url=None, cardmarket_verified=0,
                  cardmarket_provenance=None, cardmarket_verified_at=None)
    for number, name, category, dex in (
            ("1", "Reshiram & Charizard GX", "Pokemon", [643, 6]), ("2", "Pikachu", "Pokemon", None),
            ("3", "Charizard Spirit Link", "Trainer", None)):
        upsert_card(conn, card_id=f"en:x-{number}", provider_id=f"x-{number}", name=name, category=category,
                    collector_number=number, dex_ids=dex, **fields)

    def stored():
        return [(r["tcgdex_dex_ids"], r["species"]) for r in conn.execute("SELECT * FROM cards ORDER BY id")]

    assert species.apply(conn) == 2
    assert stored() == [("[643, 6]", "[6, 643]"), (None, "[25]"), (None, None)]
    assert species.apply(conn) == 0
    # A re-import without a dexId keeps the one it had.
    upsert_card(conn, card_id="en:x-1", provider_id="x-1", name="Reshiram & Charizard GX", category="Pokemon",
                collector_number="1", **fields)
    assert stored()[0][0] == "[643, 6]"


def test_apply_adds_the_column_to_a_snapshot_without_it(tmp_path):
    conn = connect(tmp_path / "x.sqlite")
    conn.execute("ATTACH DATABASE ':memory:' AS cloud")
    conn.execute("CREATE TABLE cloud.cards (id TEXT, language TEXT, category TEXT, name TEXT)")
    conn.execute("INSERT INTO cloud.cards VALUES ('ja:x-1', 'ja', 'Pokemon', 'リザードン')")
    assert species.apply(conn, "cloud") == 1
    assert json.loads(conn.execute("SELECT species FROM cloud.cards").fetchone()[0]) == [6]


def test_the_audit_reports_what_is_missing():
    result = species_audit.audit([
        card("Charizard", card_id="en:x-1"),
        card("Buried Fossil", card_id="en:x-2"),
        card("Pikachu & Nobody GX", card_id="en:x-3"),
        card("Pikachu", card_id="en:x-4", category=None),
        card("Charizard Spirit Link", card_id="en:x-5", category="Trainer"),
    ])
    assert (result["pokemon"], result["with_species"]) == (3, 2)
    assert result["unmatched_names"] == {"Buried Fossil": 1}
    assert [c["id"] for c in result["partial_tag_teams"]] == ["en:x-3"]
    assert [c["id"] for c in result["no_category_named_like_a_pokemon"]] == ["en:x-4"]
    assert result["counts"] == {"6": 1, "25": 1}
