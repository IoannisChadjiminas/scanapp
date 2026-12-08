"""GET /species, /rarities, /artists, /trainers and /checklists/{language}/{kind}/{value}."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import custom_sets, reverse_holos, species
from app.db import connect, init_catalog
from app.pattern_products import SCHEMA as PATTERN_SCHEMA
from app.routes.custom_sets import router
from app.routes.masterset import router as masterset_router

BASE_URL = "https://www.cardmarket.com/en/Pokemon/Products/Singles/{set}/{slug}"


@pytest.fixture(autouse=True)
def _fixture_rules(monkeypatch):
    monkeypatch.setattr(reverse_holos, "PATTERN_ONLY", frozenset())
    monkeypatch.setattr(species, "tcgdex_snapshot", lambda: {})


class Catalogue:
    def __init__(self, tmp_path: Path) -> None:
        self.conn = connect(tmp_path / "catalog.sqlite")
        init_catalog(self.conn)
        self.conn.executescript(PATTERN_SCHEMA)
        self.product = 1000

    def release(self, set_id, date, era, language="en"):
        self.conn.execute(
            "INSERT INTO set_releases (language, set_id, release_date, fetched_at, era) VALUES (?, ?, ?, 'x', ?)",
            (language, set_id, date, era))

    def add(self, set_id, number, name, *, language="en", category="Pokemon", rarity="Common",
            illustrator=None, variants=None, image=True):
        card_id = f"{language}:{set_id}-{number}"
        self.conn.execute(
            "INSERT INTO cards (id, provider_id, name, set_id, set_name, collector_number, language, category,"
            " rarity, illustrator, variants_json, cardmarket_url, remote_image_url)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (card_id, card_id, name, set_id, f"Set {set_id}", number, language, category, rarity, illustrator,
             json.dumps({"normal": True} if variants is None else variants),
             BASE_URL.format(set=set_id, slug=f"Card-{number}-V1"),
             f"https://assets.tcgdex.net/{language}/x/{set_id}/{number}/high.webp" if image else None))

    def pattern(self, card_id, code, label=""):
        self.product += 1
        self.conn.execute(
            "INSERT INTO cardmarket_pattern_products (product_id, card_id, pattern, url, image, label)"
            " VALUES (?, ?, ?, ?, '', ?)",
            (self.product, card_id, code, BASE_URL.format(set="Additionals", slug=f"C-V{self.product}"), label))

    def client(self) -> TestClient:
        species.apply(self.conn)
        self.conn.commit()
        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        app.include_router(masterset_router, prefix="/api/v1")
        app.state.dbs = SimpleNamespace(catalog=self.conn)
        return TestClient(app)

    def get(self, path, **params):
        return self.client().get(f"/api/v1/{path}", params=params)


@pytest.fixture
def catalogue(tmp_path):
    c = Catalogue(tmp_path)
    c.release("old", "1999-01-09", "original")
    c.release("new", "2023-09-22", "scarlet_violet")
    both = {"normal": True, "reverse": True}
    c.add("old", "4", "Charizard", rarity="Rare", illustrator="Mitsuhiro Arita", variants={"holo": True})
    c.add("old", "58", "Pikachu", illustrator="Mitsuhiro Arita")
    c.add("new", "6", "Charizard ex", rarity="Double rare", illustrator="5ban Graphics", variants=both)
    c.add("new", "20", "Reshiram & Charizard GX", rarity="Rare", variants={"holo": True})
    c.add("new", "30", "Charizard Spirit Link", category="Trainer", illustrator="Mitsuhiro Arita")
    c.add("new", "40", "Iono", category="Trainer", rarity="Double rare")
    c.add("new", "41", "Iono's Bellibolt ex", rarity="Double rare")
    c.add("new", "42", "Professor's Research (Professor Oak)", category="Trainer")
    return c


def numbers(body):
    return [(s["section"], s["number"], s["version"]) for s in body["slots"] if s["levels"]]


def test_every_charizard(catalogue):
    response = catalogue.get("checklists/en/pokemon/6")
    assert response.status_code == 200
    body = response.json()
    assert body["rule"] == {"language": "en", "kind": "pokemon", "value": "6", "name": "Charizard",
                            "era": None, "shared": True}
    # Sets newest first, numbers in order, the Spirit Link item left out.
    assert [(s["set_id"], s["cards"], s["master"]) for s in body["sets"]] == [("new", 2, True), ("old", 1, True)]
    assert numbers(body) == [("new", "6", "normal"), ("new", "6", "reverse"), ("new", "20", "holo"),
                             ("old", "4", "holo")]
    assert body["levels"] == {"full": 3, "master": 4}
    assert all("base" not in s["levels"] for s in body["slots"])
    assert "printed_total" not in body


def test_shared_cards_can_be_left_out(catalogue):
    body = catalogue.get("checklists/en/pokemon/6", shared="false").json()
    assert body["rule"]["shared"] is False
    assert [s["number"] for s in body["slots"]] == ["6", "6", "4"]
    # The other half of the tag team still has it.
    assert [s["number"] for s in catalogue.get("checklists/en/pokemon/643").json()["slots"]] == ["20"]


def test_version_keys_and_extras_are_the_masterset_ones(catalogue):
    catalogue.pattern("en:new-6", "pokeball")
    catalogue.pattern("en:new-6", "set-logo-stamp")
    catalogue.pattern("en:new-6", "wc", "World Championships 2024 deck (Someone)")
    body = catalogue.get("checklists/en/pokemon/6").json()
    own = [s for s in body["slots"] if s["card_id"] == "en:new-6"]
    mine = catalogue.get("sets/en/new/checklist").json()["slots"]
    masterset_slots = [s for s in mine if s["card_id"] == "en:new-6"]
    assert [(s["version"], s["option"], s["listing_url"]) for s in own] == [
        (s["version"], s["option"], s["listing_url"]) for s in masterset_slots]
    assert [s["version"] for s in own] == ["normal", "reverse", "pattern:pokeball", "extra:set-logo-stamp"]
    assert [o["id"] for o in body["options"]] == ["ball_patterns", "extras"]
    assert "World" not in json.dumps(body)


def test_a_card_whose_set_has_no_master_still_counts_once(catalogue):
    # One card without finish data turns Master off for its whole set, as in
    # that set's own checklist, even though the card is not in this rule.
    catalogue.add("new", "99", "Nest Ball", category="Trainer", variants={})
    body = catalogue.get("checklists/en/pokemon/6").json()
    assert {s["set_id"]: s["master"] for s in body["sets"]} == {"new": False, "old": True}
    assert body["levels"] == {"full": 3, "master": 3}
    assert [s["levels"] for s in body["slots"]] == [["full", "master"]] * 3


def test_a_rarity_checklist_with_and_without_an_era(catalogue):
    catalogue.add("old", "5", "Clefairy", rarity="Double rare")
    body = catalogue.get("checklists/en/rarity/double rare").json()
    assert body["rule"]["name"] == "Double rare" and body["rule"]["value"] == "double rare"
    assert [s["card_id"] for s in body["slots"] if "full" in s["levels"]] == [
        "en:new-6", "en:new-40", "en:new-41", "en:old-5"]
    narrowed = catalogue.get("checklists/en/rarity/Double rare", era="original").json()
    assert narrowed["rule"]["era"] == "original"
    assert [s["card_id"] for s in narrowed["slots"]] == ["en:old-5"]
    assert catalogue.get("checklists/en/rarity/Double rare", era="xy").status_code == 404


def test_an_artist_checklist(catalogue):
    body = catalogue.get("checklists/en/artist/mitsuhiro arita").json()
    assert body["rule"]["name"] == "Mitsuhiro Arita"
    assert [s["card_id"] for s in body["slots"]] == ["en:new-30", "en:old-4", "en:old-58"]


def test_a_trainer_checklist_and_picker(catalogue):
    body = catalogue.get("checklists/en/trainer/iono").json()
    assert body["rule"]["name"] == "Iono"
    assert [s["name"] for s in body["slots"]] == ["Iono", "Iono's Bellibolt ex"]
    oak = catalogue.get("checklists/en/trainer/Professor Oak").json()
    assert [s["number"] for s in oak["slots"]] == ["42"]
    # The picker offers trainers who have Pokémon of their own.
    assert catalogue.get("trainers", language="en").json()["trainers"] == [
        {"value": "Iono", "name": "Iono", "cards": 2}]


def test_more_than_2000_counted_slots_is_413(catalogue, monkeypatch):
    assert custom_sets.LIMIT == 2000
    for n in range(1, 1002):
        catalogue.add("new", str(1000 + n), "Pikachu", rarity="Promo", illustrator="Many",
                      variants={"normal": True, "reverse": True}, image=False)
    # 1001 cards, 2002 slots at Every version.
    assert catalogue.get("checklists/en/artist/Many").status_code == 413
    monkeypatch.setattr(custom_sets, "LIMIT", 2)
    assert catalogue.get("checklists/en/rarity/promo").status_code == 413  # more cards than that
    assert catalogue.get("checklists/en/pokemon/643").status_code == 200


def test_pocket_and_duplicated_listings_are_absent(catalogue):
    for set_id in ("A1", "P-A", "exu"):
        catalogue.add(set_id, "1", "Charizard ex", rarity="One Diamond", illustrator="Pocket Artist")
    body = catalogue.get("checklists/en/pokemon/6").json()
    assert [s["set_id"] for s in body["sets"]] == ["new", "old"]
    assert catalogue.get("checklists/en/rarity/One Diamond").status_code == 404
    assert catalogue.get("checklists/en/artist/Pocket Artist").status_code == 404
    assert "One Diamond" not in catalogue.get("rarities", language="en").text
    assert "Pocket Artist" not in catalogue.get("artists", language="en").text
    listed = catalogue.get("species", language="en").json()["species"]
    assert next(s for s in listed if s["number"] == 6)["cards"] == 3


def test_the_species_list(catalogue):
    response = catalogue.get("species", language="en")
    body = response.json()
    assert [(s["number"], s["name"], s["cards"]) for s in body["species"]] == [
        (6, "Charizard", 3), (25, "Pikachu", 1), (643, "Reshiram", 1), (939, "Bellibolt", 1)]
    # The newest card that shows the Pokémon alone gives the picture.
    pictures = {s["number"]: s["image_url"] for s in body["species"]}
    assert "/new/6/" in pictures[6] and "/new/20/" in pictures[643] and "/old/58/" in pictures[25]
    assert response.headers["etag"] == f'"{body["revision"]}"'


def test_japanese_uses_japanese_names(catalogue):
    catalogue.add("SV9", "006", "リザードンex", language="ja")
    assert catalogue.get("species", language="ja").json()["species"][0]["name"] == "リザードン"
    body = catalogue.get("checklists/ja/pokemon/6").json()
    assert body["rule"]["name"] == "リザードン" and [s["card_id"] for s in body["slots"]] == ["ja:SV9-006"]
    # Unreviewed Japanese sets offer no Master of their own.
    assert body["sets"][0]["master"] is False


def test_the_rarity_and_artist_lists(catalogue):
    rarities = catalogue.get("rarities", language="en").json()["rarities"]
    assert next(r for r in rarities if r["value"] == "rare") == {
        "value": "rare", "label": "Rare", "cards": 2,
        "eras": [{"era": "scarlet_violet", "cards": 1}, {"era": "original", "cards": 1}]}
    assert catalogue.get("artists", language="en").json()["artists"] == [
        {"value": "5ban Graphics", "name": "5ban Graphics", "cards": 1},
        {"value": "Mitsuhiro Arita", "name": "Mitsuhiro Arita", "cards": 3}]


@pytest.mark.parametrize("path", [
    "checklists/en/pokemon/6", "checklists/en/artist/Mitsuhiro Arita", "species?language=en",
    "rarities?language=en", "artists?language=en", "trainers?language=en",
])
def test_etag_and_304(catalogue, path):
    client = catalogue.client()
    first = client.get(f"/api/v1/{path}")
    revision = first.json()["revision"]
    assert first.headers["etag"] == f'"{revision}"' and first.headers["cache-control"] == "no-cache"
    for header in (f'"{revision}"', f'W/"{revision}-gzip"', f'"{revision}-br"'):
        cached = client.get(f"/api/v1/{path}", headers={"If-None-Match": header})
        assert cached.status_code == 304 and cached.content == b""


def test_unknown_rules_and_languages(catalogue):
    for path in ("checklists/zh-tw/pokemon/6", "checklists/en/type/fire", "checklists/en/pokemon/0",
                 "checklists/en/pokemon/charizard", "checklists/en/pokemon/150", "checklists/en/artist/Nobody",
                 "checklists/en/rarity/none"):
        assert catalogue.get(path).status_code == 404, path
    assert catalogue.get("species", language="fr").status_code == 404


def test_a_card_says_its_species(catalogue):
    from app.routes.cards import router as cards_router

    client = catalogue.client()
    client.app.include_router(cards_router, prefix="/api/v1")
    assert client.get("/api/v1/cards/en:new-6").json()["species"] == [6]
    assert sorted(client.get("/api/v1/cards/en:new-20").json()["species"]) == [6, 643]
    assert client.get("/api/v1/cards/en:new-30").json()["species"] == []
