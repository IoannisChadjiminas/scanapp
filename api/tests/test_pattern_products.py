"""Poké Ball, Master Ball and other reverse patterns sold as their own products."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import pattern_products
from app.cardmarket import variants_for_row
from app.config import get_settings
from app.db import connect, init_catalog
from app.pattern_products import apply_reviewed_file, read_reviewed
from app.price_sources import import_guide, product_id_for_url, trend_for_url

BASE = "https://www.cardmarket.com/en/Pokemon/Products/Singles"
MAIN = f"{BASE}/Prismatic-Evolutions/Exeggcute-PRE001"
POKE = f"{BASE}/Prismatic-Evolutions-Additionals/Exeggcute-V1-xPRE001"
MASTER = f"{BASE}/Prismatic-Evolutions-Additionals/Exeggcute-V2-xPRE001"
IMG = "https://product-images.s3.cardmarket.com/51/xPRE/{0}/{0}.jpg"


def _catalog(tmp_path):
    conn = connect(tmp_path / "catalog.sqlite")
    init_catalog(conn)
    conn.execute(
        "INSERT INTO cards (id, provider_id, name, set_id, set_name, collector_number, language,"
        " variants_json, cardmarket_id, cardmarket_url) VALUES (?,?,?,?,?,?,?,?,?,?)",
        ("en:sv08.5-001", "sv08.5-001", "Exeggcute", "sv08.5", "Prismatic Evolutions", "001", "en",
         json.dumps({"normal": True, "reverse": True}), 805390, MAIN),
    )
    conn.commit()
    return conn


def _file(tmp_path, rows):
    path = tmp_path / "patterns.csv"
    lines = ["card_id,pattern,product_id,url,image"]
    lines += [f"en:sv08.5-001,{pattern},{product},{url},{IMG.format(product)}" for pattern, product, url in rows]
    path.write_text("\n".join(lines) + "\n")
    return path


ROWS = [("pokeball", 806408, POKE), ("masterball", 806409, MASTER)]


def test_patterns_are_versions_after_the_card_itself(tmp_path):
    conn = _catalog(tmp_path)
    assert apply_reviewed_file(conn, _file(tmp_path, ROWS)) == 2
    row = conn.execute("SELECT * FROM cards WHERE id = 'en:sv08.5-001'").fetchone()
    found = variants_for_row(conn, row)
    assert [(v["url"], v["label"]) for v in found] == [
        (MAIN, "Normal"), (POKE, "Poké Ball"), (MASTER, "Master Ball"),
    ]
    assert found[2]["image"] == "/api/v1/cardmarket/listing-images/806409.jpg"
    # The app tells a pattern from the card's own listing by this flag.
    assert [bool(v.get("pattern")) for v in found] == [False, True, True]
    from app.schemas import CardmarketVariant

    assert [CardmarketVariant.model_validate(v).pattern for v in found] == [False, True, True]


def test_each_pattern_is_priced_from_its_own_product(tmp_path):
    conn = _catalog(tmp_path)
    apply_reviewed_file(conn, _file(tmp_path, ROWS))
    import_guide(conn, {"version": 1, "createdAt": "2026-11-24T02:00:00+0100", "priceGuides": [
        {"idProduct": 805390, "low": 0.02, "trend": 0.03},
        {"idProduct": 806408, "low": 0.02, "trend": 0.25},
        # Sellers file the Master Ball copies as reverse holos: the plain trend is empty.
        {"idProduct": 806409, "low": 0.7, "trend": 0, "trend-holo": 1.74},
    ]})
    assert product_id_for_url(conn, MASTER) == 806409
    assert trend_for_url(conn, POKE) == 0.25
    assert trend_for_url(conn, MASTER) == 1.74
    assert trend_for_url(conn, MAIN) == 0.03


def test_the_card_route_sends_each_version_with_its_trend(tmp_path):
    from app.routes.cards import get_card

    conn = _catalog(tmp_path)
    apply_reviewed_file(conn, _file(tmp_path, ROWS))
    import_guide(conn, {"version": 1, "createdAt": "2026-11-24T02:00:00+0100", "priceGuides": [
        {"idProduct": 805390, "low": 0.02, "trend": 0.03},
        {"idProduct": 806408, "low": 0.02, "trend": 0.25},
    ]})
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(dbs=SimpleNamespace(catalog=conn))))
    summary = get_card("en:sv08.5-001", request)
    trends = {v.label: v.trend for v in summary.cardmarket_variants}
    assert trends["Poké Ball"] == 0.25 and trends["Normal"] == 0.03


def test_search_sends_versions_only_when_asked(tmp_path):
    from app.routes.cards import search_cards

    conn = _catalog(tmp_path)
    apply_reviewed_file(conn, _file(tmp_path, ROWS))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(dbs=SimpleNamespace(catalog=conn))))
    plain = search_cards(request, card_ids=["en:sv08.5-001"], sort="newest", preset="", ownership="any")
    asked = search_cards(request, card_ids=["en:sv08.5-001"], sort="newest", preset="", ownership="any", versions=True)
    assert plain.items[0].cardmarket_variants == []
    assert [v.label for v in asked.items[0].cardmarket_variants] == ["Normal", "Poké Ball", "Master Ball"]


def test_a_scan_candidate_carries_each_version_trend(tmp_path):
    from app.cardmarket import apply_variants_to_candidate

    conn = _catalog(tmp_path)
    apply_reviewed_file(conn, _file(tmp_path, ROWS))
    import_guide(conn, {"version": 1, "createdAt": "2026-11-24T02:00:00+0100", "priceGuides": [
        {"idProduct": 805390, "low": 0.02, "trend": 0.03},
        {"idProduct": 806408, "low": 0.02, "trend": 0.25},
    ]})
    item = {"card_id": "en:sv08.5-001"}
    apply_variants_to_candidate(conn, item)
    trends = {v["label"]: v["trend"] for v in item["cardmarket_variants"]}
    assert trends["Poké Ball"] == 0.25 and trends["Normal"] == 0.03


def test_loading_again_replaces_the_list(tmp_path):
    conn = _catalog(tmp_path)
    apply_reviewed_file(conn, _file(tmp_path, ROWS))
    apply_reviewed_file(conn, _file(tmp_path, ROWS[:1]))
    row = conn.execute("SELECT * FROM cards WHERE id = 'en:sv08.5-001'").fetchone()
    assert [v["label"] for v in variants_for_row(conn, row)] == ["Normal", "Poké Ball"]


def test_the_setting_turns_patterns_off(tmp_path, monkeypatch):
    conn = _catalog(tmp_path)
    apply_reviewed_file(conn, _file(tmp_path, ROWS))
    monkeypatch.setattr(get_settings(), "pattern_versions", False)
    row = conn.execute("SELECT * FROM cards WHERE id = 'en:sv08.5-001'").fetchone()
    assert variants_for_row(conn, row) == []


def test_unconfirmed_pattern_is_a_ball_pattern():
    assert pattern_products.label("", f"{BASE}/MEGA-Dream-ex-Additionals/Charcadet-V2-xm2a030") == "Ball pattern"
    assert pattern_products.label("team-rocket", POKE) == "Team Rocket"


def test_a_pattern_photo_is_saved_on_first_request(tmp_path, monkeypatch):
    from app.routes.cardmarket import listing_image

    conn = _catalog(tmp_path)
    apply_reviewed_file(conn, _file(tmp_path, ROWS))
    asked = []

    def fake_fetch(source, target):
        asked.append(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\xff\xd8\xffjpeg")
        return True

    monkeypatch.setattr(pattern_products, "fetch_image", fake_fetch)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        settings=SimpleNamespace(data_dir=str(tmp_path)), dbs=SimpleNamespace(catalog=conn))))
    response = listing_image("806409", request)
    assert Path(response.path).read_bytes() == b"\xff\xd8\xffjpeg"
    listing_image("806409", request)  # cached: no second fetch
    assert asked == [IMG.format(806409)]
    with pytest.raises(HTTPException):
        listing_image("123", request)  # not a pattern product


def test_the_shipped_list():
    rows = read_reviewed()
    assert len(rows) == 2537
    by_product = {row["product_id"]: row for row in rows}
    # Every Base Set Shadowless listing is one, Charmander's, Pikachu's and
    # Machamp's included: without them eBay priced those slabs as Unlimited.
    for product in (660182, 660169, 660220):
        assert by_product[product]["pattern"] == "shadowless"
    # Cardmarket's V1 is the Poké Ball even where TCGdex says otherwise (White Flare Swadloon).
    assert by_product[836496]["pattern"] == "pokeball" and "-V1-" in by_product[836496]["url"]
    assert by_product[837231]["card_id"] == "ja:SV2a-001" and by_product[837231]["pattern"] == "masterball"


def test_perfect_order_additionals_are_named():
    from app.pattern_products import label

    gengar = sorted((row["url"].rsplit("/", 1)[1], label(row["pattern"], row["url"]))
                    for row in read_reviewed() if row["card_id"] == "en:me03-050")
    assert gengar == [("Gengar-V1-xPOR050", "Cosmos holo, GameStop stamp"),
                      ("Gengar-V2-xPOR050", "Cosmos holo, EB Games stamp"),
                      ("Gengar-V3-xPOR050", "Cosmos holo")]


def test_photo_captions_win_over_tcgdex():
    by_product = {row["product_id"]: row for row in read_reviewed()}
    # TCGdex says plain holo; Cardmarket's photo says "Pokémon Center Stamped".
    assert by_product[828209]["pattern"] == "pokemon-center-stamp"  # Team Rocket's Tyranitar V3
    assert by_product[891754]["card_id"] == "en:me02-053"  # Flygon V2: its address says 052


def test_a_row_can_carry_its_own_name():
    by_product = {row["product_id"]: row for row in read_reviewed()}
    # World Championships deck copies and Base Set Shadowless are named per row.
    assert by_product[871516]["label"] == "World Championships 2005 deck (Jeremy Maron)"
    assert by_product[660227]["label"] == "Shadowless"  # Alakazam V2
    assert pattern_products.label("pokeball", POKE, "Shadowless") == "Shadowless"
    assert pattern_products.label("pokeball", POKE) == "Poké Ball"


def test_mega_dream_patterns_are_named_from_their_photos():
    by_product = {row["product_id"]: row for row in read_reviewed()}
    assert by_product[861529]["pattern"] == "quickball"  # Yanma
    assert by_product[861583]["pattern"] == "team-rocket"  # Team Rocket's Articuno
    unnamed = sorted(row["card_id"] for row in read_reviewed() if not row["pattern"])
    # No photo on Cardmarket yet, Ethan's Pinsir (001) included: none is guessed.
    assert unnamed == ["ja:M2a-001", "ja:M2a-030", "ja:M2a-140"]


def test_numbered_listings_with_a_reviewed_name():
    from app.cardmarket import variant_record

    tinsel = variant_record({"url": f"{BASE}/Scarlet-Violet-Energies/Basic-Fire-Energy-V2-SVE018",
                             "name": "Basic Fire Energy (SVE 018)From 0,02 €", "card_id": "en:sve-018"})
    winner = variant_record({"url": f"{BASE}/SV-Black-Star-Promos/Pikachu-V6-SVP225",
                             "name": "Pikachu (SVP 225)From 48,00 €", "card_id": "en:svp-225"})
    assert (tinsel["label"], winner["label"]) == ("Tinsel", "League winner stamp")


def test_the_photo_host_mislabels_its_pictures(tmp_path, monkeypatch):
    import httpx

    class Reply:
        status_code = 200
        headers = {"content-type": "multerS3.AUTO_CONTENT_TYPE"}
        content = b"\xff\xd8\xff\xe0 photo"

    monkeypatch.setattr(httpx, "get", lambda *args, **kwargs: Reply())
    assert pattern_products.fetch_image(IMG.format(806409), tmp_path / "806409.jpg")
    Reply.content = b"<?xml version='1.0'?><Error>AccessDenied</Error>"
    assert not pattern_products.fetch_image(IMG.format(806408), tmp_path / "806408.jpg")


def test_japanese_pattern_cards_have_no_plain_reverse():
    from app.reverse_holos import PATTERN_ONLY, with_reverse

    for card_id in ("ja:SV8a-001", "ja:SV11B-001", "ja:SV11W-001", "ja:M2a-001", "ja:SV2a-001"):
        card = {"id": card_id, "set_id": card_id[3:].split("-")[0], "collector_number": "001",
                "rarity": "Common", "name": "x", "language": "ja"}
        assert card_id in PATTERN_ONLY
        assert with_reverse({"normal": True, "reverse": True}, card)["reverse"] is False
    # English pattern sets keep their plain reverse.
    assert "en:sv08.5-001" not in PATTERN_ONLY


def test_stamped_promos_and_unseen_patterns_are_not_called_ball_names():
    """Glaceon ex's two listings are stamped promos and Air Balloon's second
    is a 30th anniversary stamp, as their photos say (so are Pokégear 3.0's
    and Hilda's); Ethan's Pinsir has no
    photo yet, so its pattern is not guessed."""
    listed = {row["product_id"]: row["pattern"] for row in pattern_products.read_reviewed()}
    assert listed[810425] == "surprise-box-stamp"
    assert listed[845410] == "holiday-calendar-2025-stamp"
    assert listed[922111] == listed[922116] == listed[922118] == "30th-stamp"
    # Lucario ex, Snorlax ex and Lugia ex: a set logo stamp and an oversized card.
    assert [listed[p] for p in (845429, 841278, 841280)] == ["set-logo-stamp"] * 3
    assert [listed[p] for p in (845430, 841279, 841281)] == ["oversized"] * 3
    # An ex card has no ball pattern.
    assert not [
        row["url"] for row in pattern_products.read_reviewed()
        if "-ex-V" in row["url"] and row["pattern"].endswith("ball")
    ]
    assert listed[861527] == ""
    assert pattern_products.label(listed[810425], "") == "Surprise Box stamp"
    assert pattern_products.label(listed[861527], "") == "Ball pattern"
    # Every named pattern has a label: a known one, or the row's own reviewed name.
    assert not [
        row["product_id"] for row in pattern_products.read_reviewed()
        if row["pattern"] and row["pattern"] not in pattern_products.LABELS and not row["label"]
    ]
