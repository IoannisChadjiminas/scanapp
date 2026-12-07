"""GET /sets/{language}/{set_id}/checklist: levels, options, version keys, ETag."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import masterset, reverse_holos
from app.db import connect, init_catalog
from app.pattern_products import SCHEMA as PATTERN_SCHEMA
from app.routes.masterset import router

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import masterset_audit as audit  # noqa: E402

BASE_URL = "https://www.cardmarket.com/en/Pokemon/Products/Singles/{set}/{slug}"


@pytest.fixture(autouse=True)
def _no_pattern_only(monkeypatch):
    """Fixture cards carry real set ids; keep the reverse rules out of the counts."""
    monkeypatch.setattr(reverse_holos, "PATTERN_ONLY", frozenset())


class Catalogue:
    def __init__(self, tmp_path: Path) -> None:
        self.conn = connect(tmp_path / "catalog.sqlite")
        init_catalog(self.conn)
        self.conn.executescript(PATTERN_SCHEMA)
        self.product = 1000

    def add_set(self, language, set_id, name, count, *, total=None, finish=None, first_edition=False,
                prefix="", numbers=None):
        """`count` cards numbered 1..count (or `numbers`); `finish(i)` gives the variants of card i."""
        finish = finish or (lambda i: {"normal": True})
        for i, number in enumerate(numbers or [str(n) for n in range(1, count + 1)], 1):
            variants = {**finish(i), **({"firstEdition": True} if first_edition else {})}
            card_id = f"{language}:{set_id}-{number}"
            self.conn.execute(
                "INSERT INTO cards (id, provider_id, name, set_id, set_name, collector_number, language, rarity,"
                " variants_json, cardmarket_url) VALUES (?, ?, ?, ?, ?, ?, ?, 'Common', ?, ?)",
                (card_id, card_id, f"Card {number}", set_id, name, f"{prefix}{number}", language,
                 json.dumps(variants), BASE_URL.format(set=set_id, slug=f"Card-{number}-V1")),
            )
        if total:
            self.conn.execute(
                "INSERT INTO set_totals (language, set_id, official_total, fetched_at) VALUES (?, ?, ?, 'x')",
                (language, set_id, total))
        self.conn.commit()

    def pattern(self, language, set_id, number, code, label=""):
        self.product += 1
        self.conn.execute(
            "INSERT INTO cardmarket_pattern_products (product_id, card_id, pattern, url, image, label)"
            " VALUES (?, ?, ?, ?, '', ?)",
            (self.product, f"{language}:{set_id}-{number}", code,
             BASE_URL.format(set=set_id + "-Additionals", slug=f"Card-{number}-V{self.product}"), label))
        self.conn.commit()

    def client(self) -> TestClient:
        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        app.state.dbs = SimpleNamespace(catalog=self.conn)
        return TestClient(app)


@pytest.fixture
def catalogue(tmp_path):
    return Catalogue(tmp_path)


def get(catalogue, language, set_id):
    return catalogue.client().get(f"/api/v1/sets/{language}/{set_id}/checklist")


def levels(response):
    return tuple(response.json()["levels"][k] for k in ("base", "full", "master"))


def reverse_up_to(count):
    return lambda i: {"normal": True, "reverse": i <= count}


def test_151_english_is_165_207_360_and_stamps_are_extras(catalogue):
    catalogue.add_set("en", "sv03.5", "151", 207, total=165, finish=reverse_up_to(153))
    catalogue.pattern("en", "sv03.5", 1, "set-logo-stamp")
    response = get(catalogue, "en", "sv03.5")
    assert response.status_code == 200
    body = response.json()
    assert levels(response) == (165, 207, 360)
    assert body["printed_total"] == 165
    assert [o["id"] for o in body["options"]] == ["extras"]
    extra = [s for s in body["slots"] if s["option"] == "extras"]
    assert [(s["version"], s["levels"]) for s in extra] == [("extra:set-logo-stamp", [])]
    secret = next(s for s in body["slots"] if s["number"] == "207")
    assert secret["levels"] == ["full", "master"] and secret["section"] == "Secret rares"
    first = [s["version"] for s in body["slots"] if s["number"] == "1"]
    assert first == ["normal", "reverse", "extra:set-logo-stamp"]


def test_prismatic_evolutions_has_ball_patterns_as_an_option(catalogue):
    catalogue.add_set("en", "sv08.5", "Prismatic Evolutions", 180, total=131, finish=reverse_up_to(100))
    for number in range(1, 101):
        catalogue.pattern("en", "sv08.5", number, "pokeball")
    for number in range(1, 68):
        catalogue.pattern("en", "sv08.5", number, "masterball")
    response = get(catalogue, "en", "sv08.5")
    body = response.json()
    assert levels(response) == (131, 180, 447)
    assert body["options"] == [{"id": "ball_patterns", "label": "Ball patterns", "default": True, "slots": 167}]
    one = [s["version"] for s in body["slots"] if s["number"] == "1"]
    assert one == ["normal", "reverse", "pattern:pokeball", "pattern:masterball"]
    ball = next(s for s in body["slots"] if s["version"] == "pattern:masterball")
    assert ball["option"] == "ball_patterns" and ball["levels"] == ["master"]


def test_crown_zenith_counts_its_galarian_gallery(catalogue):
    catalogue.add_set("en", "swsh12.5", "Crown Zenith", 160, total=159, finish=reverse_up_to(112))
    catalogue.add_set("en", "swsh12.5gg", "Crown Zenith Galarian Gallery", 70, prefix="GG",
                      finish=lambda i: {"holo": True})
    response = get(catalogue, "en", "swsh12.5")
    body = response.json()
    assert levels(response) == (159, 230, 342)
    assert body["companions"] == [{"set_id": "swsh12.5gg", "name": "Crown Zenith Galarian Gallery"}]
    gallery = [s for s in body["slots"] if s["number"].startswith("GG")]
    assert len(gallery) == 70
    assert {s["section"] for s in gallery} == {"Crown Zenith Galarian Gallery"}
    assert all("base" not in s["levels"] for s in gallery)
    # The gallery is part of its main set, never a set of its own.
    assert get(catalogue, "en", "swsh12.5gg").status_code == 404


def test_base_set_editions(catalogue):
    catalogue.add_set("en", "base1", "Base Set", 102, total=102, first_edition=True,
                      finish=lambda i: {"holo": True} if i <= 16 else {"normal": True})
    for number in range(1, 103):
        catalogue.pattern("en", "base1", number, "shadowless", "Shadowless")
    response = get(catalogue, "en", "base1")
    body = response.json()
    assert levels(response) == (102, 102, 306)
    assert body["options"] == [{"id": "editions", "label": "Editions", "default": True, "slots": 204}]
    card = [(s["version"], s["label"]) for s in body["slots"] if s["number"] == "1"]
    assert card == [("holo", "Holo (Unlimited)"), ("1st", "1st Edition"), ("shadowless", "Shadowless")]


def test_a_set_with_no_printed_total_has_no_base_and_no_reverse(catalogue):
    catalogue.add_set("en", "tk-xy-p", "XY trainer Kit (Pikachu Libre)", 30)
    response = get(catalogue, "en", "tk-xy-p")
    body = response.json()
    assert body["printed_total"] is None
    assert levels(response) == (None, 30, 30)
    assert "reverse" not in {s["version"] for s in body["slots"]}


def test_black_star_promos_count_every_number_in_base(catalogue):
    # The catalogue gives SVP's cards a total that goes stale with each new
    # promo (225 on all 226 cards on staging); Base is still every number.
    catalogue.add_set("en", "svp", "SVP Black Star Promos", 30, total=29)
    catalogue.pattern("en", "svp", 1, "staff-stamp", "Staff stamp")
    catalogue.pattern("en", "svp", 2, "jumbo", "Jumbo")
    response = get(catalogue, "en", "svp")
    body = response.json()
    assert body["printed_total"] is None
    assert levels(response) == (30, 30, 30)
    assert {s["section"] for s in body["slots"]} == {"Main set"}
    # Stamped and jumbo copies are Extras: offered, never counted.
    assert [s["version"] for s in body["slots"] if s["option"] == "extras"] == ["extra:staff-stamp", "extra:jumbo"]


def test_world_championship_decks_are_never_returned(catalogue):
    catalogue.add_set("en", "ecard1", "Expedition Base Set", 3, total=3)
    catalogue.pattern("en", "ecard1", 1, "wc", "World Championships 2004 deck (Kevin Nguyen)")
    body = get(catalogue, "en", "ecard1").json()
    assert len(body["slots"]) == 3 and body["options"] == []
    assert "World" not in json.dumps(body)


def test_japanese_master_needs_a_reviewed_set(catalogue):
    for set_id, name in (("SV2a", "Pokémon Card 151"), ("SV9", "Battle Partners")):
        catalogue.add_set("ja", set_id, name, 210, total=165)
        for number in range(1, 154):
            catalogue.pattern("ja", set_id, number, "pokeball")
            catalogue.pattern("ja", set_id, number, "masterball")
    reviewed = get(catalogue, "ja", "SV2a")
    assert levels(reviewed) == (165, 210, 516)
    assert len(reviewed.json()["slots"]) == 516
    unreviewed = get(catalogue, "ja", "SV9")
    assert levels(unreviewed) == (165, 210, None)
    body = unreviewed.json()
    assert body["options"] == [] and len(body["slots"]) == 210
    assert all(s["levels"] in (["base", "full"], ["full"]) for s in body["slots"])


def test_a_card_without_finish_data_turns_master_off(catalogue):
    catalogue.add_set("en", "xy1", "XY", 5, total=5, finish=lambda i: {} if i == 3 else {"normal": True})
    response = get(catalogue, "en", "xy1")
    assert levels(response) == (5, 5, None)
    assert next(s for s in response.json()["slots"] if s["number"] == "3")["version"] is None
    catalogue.add_set("en", "me06", "Delta Reign", 4, total=4)
    assert levels(get(catalogue, "en", "me06")) == (4, 4, None)  # master_unavailable in the rules


def test_pocket_other_languages_and_unknown_sets_are_not_offered(catalogue):
    catalogue.add_set("en", "A1", "Genetic Apex", 3, total=3)
    catalogue.add_set("en", "P-A", "Promo-A", 3)
    catalogue.add_set("zh-tw", "SV1", "Chinese", 3, total=3)
    catalogue.add_set("en", "ok", "Fine", 3, total=3)
    assert get(catalogue, "en", "ok").status_code == 200
    for language, set_id in (("en", "A1"), ("en", "P-A"), ("zh-tw", "SV1"), ("en", "nope"), ("fr", "ok")):
        assert get(catalogue, language, set_id).status_code == 404, (language, set_id)


def test_revision_etag_and_304(catalogue):
    catalogue.add_set("en", "ok", "Fine", 3, total=3)
    first = get(catalogue, "en", "ok")
    revision = first.json()["revision"]
    assert first.headers["etag"] == f'"{revision}"'
    client = catalogue.client()
    url = "/api/v1/sets/en/ok/checklist"
    again = client.get(url)
    assert again.json() == first.json()
    # Staging's proxy compresses responses and rewrites the tag to
    # W/"<revision>-gzip"; the app sends that back as it received it.
    for header in (f'"{revision}"', f'W/"{revision}"', f'"x", "{revision}"', "*",
                   f'W/"{revision}-gzip"', f'"{revision}-br"', f'W/"{revision}-zstd"'):
        cached = client.get(url, headers={"If-None-Match": header})
        assert cached.status_code == 304 and cached.content == b"" and cached.headers["etag"] == f'"{revision}"'
    assert client.get(url, headers={"If-None-Match": '"other"'}).status_code == 200
    assert client.get(url, headers={"If-None-Match": f'W/"{revision}-deflate2"'}).status_code == 200
    # A different set's content has a different revision.
    catalogue.add_set("en", "ok2", "Fine 2", 4, total=4)
    assert get(catalogue, "en", "ok2").json()["revision"] != revision


def test_version_keys_are_stable_and_unique_per_card(catalogue):
    catalogue.add_set("en", "ok", "Fine", 2, total=2, finish=reverse_up_to(2))
    catalogue.pattern("en", "ok", 1, "pokeball")
    catalogue.pattern("en", "ok", 1, "team-rocket")
    catalogue.pattern("en", "ok", 1, "gamestop-stamp")
    catalogue.pattern("en", "ok", 1, "gamestop-stamp")
    first = get(catalogue, "en", "ok").json()["slots"]
    keys = [(s["card_id"], s["version"]) for s in first]
    assert len(keys) == len(set(keys))
    assert [s["version"] for s in first if s["number"] == "1"] == [
        "normal", "reverse", "pattern:pokeball", "pattern:team-rocket",
        "extra:gamestop-stamp", "extra:gamestop-stamp-2"]
    assert get(catalogue, "en", "ok").json()["slots"] == first


def test_the_audit_script_counts_the_same_as_the_endpoint(catalogue):
    catalogue.add_set("en", "sv03.5", "151", 207, total=165, finish=reverse_up_to(153))
    catalogue.pattern("en", "sv03.5", 1, "set-logo-stamp")
    catalogue.pattern("en", "sv03.5", 2, "pokeball")
    from app.routes.masterset import _cards
    cards = _cards(catalogue.conn, "en", "sv03.5")
    row = audit.audit_set({"language": "en", "set_id": "sv03.5", "set_name": "151"}, cards,
                          audit._label_classes(audit.load_rules()))
    body = get(catalogue, "en", "sv03.5").json()
    assert (row["base"], row["full"], row["master"]) == (
        body["levels"]["base"], body["levels"]["full"], body["levels"]["master"])
    assert audit.classify is masterset.classify


def test_every_slot_carries_its_own_listing_url(catalogue):
    catalogue.add_set("en", "sv03.5", "151", 3, total=3, finish=reverse_up_to(3))
    catalogue.pattern("en", "sv03.5", 1, "pokeball")
    catalogue.conn.execute("UPDATE cards SET cardmarket_verified = 1")
    slots = get(catalogue, "en", "sv03.5").json()["slots"]
    own = BASE_URL.format(set="sv03.5", slug="Card-1-V1")
    first = {s["version"]: s["listing_url"] for s in slots if s["number"] == "1"}
    assert first["normal"] == own and first["reverse"] == own
    assert first["pattern:pokeball"].startswith(BASE_URL.format(set="sv03.5-Additionals", slug="Card-1-V"))
    assert first["pattern:pokeball"] != own
    assert all("listing_url" in s for s in slots)


def test_a_first_edition_flag_has_no_listing_of_its_own(catalogue):
    catalogue.add_set("en", "base1", "Base Set", 2, total=2, first_edition=True)
    catalogue.conn.execute("UPDATE cards SET cardmarket_verified = 1")
    slots = get(catalogue, "en", "base1").json()["slots"]
    first = {s["version"]: s["listing_url"] for s in slots if s["number"] == "1"}
    assert first["1st"] is None
    assert first["normal"] == BASE_URL.format(set="base1", slug="Card-1-V1")
