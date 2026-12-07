"""The reviewed catalogue corrections re-applied on every catalogue load."""

import json
from pathlib import Path

from app import catalogue_corrections
from app.db import connect, init_catalog

DOCS = Path(__file__).resolve().parents[2] / "docs"
SVP = "https://www.cardmarket.com/en/Pokemon/Products/Singles/SV-Black-Star-Promos/Charizard-ex-"


def _catalogue(tmp_path):
    conn = connect(tmp_path / "catalog.sqlite")
    init_catalog(conn)
    return conn


def _product(conn, url, card_id, image=None):
    conn.execute(
        "INSERT INTO cardmarket_expansion_products(url,expansion,name,source,card_id,matched,imported_at,listing_image_url)"
        " VALUES (?,?,?,?,?,1,'now',?)", (url, url.split("/")[-2], "x", "crawl", card_id, image))


def test_the_shipped_file_matches_the_rollback_records():
    rows = catalogue_corrections.load()
    unlinked = {r["url"]: r["card_id"] for r in rows if r["action"] == "unlink"}
    for name in ("catalogue-ja-xy-links-20261125.json", "catalogue-foreign-prints-20261125.json",
                 "catalogue-foreign-prints-2-20261125.json"):
        for row in json.loads((DOCS / name).read_text())["unlinked"]:
            assert unlinked.pop(row["url"]) == row["card_id"]
    assert unlinked == {SVP + "V2-SVP196": "en:svp-196"}
    moves = [r for r in rows if r["action"] == "replace_url"]
    assert (moves[0]["url"], moves[0]["new_url"]) == (SVP + "V1-SVP196", SVP + "V3-SVP196")
    # 29 November 2026: addresses that were another version's listing (Shadowless,
    # a stamp, an oversized card) now name the card's own, whose product it already had.
    later = {r["card_id"]: r["new_url"].rsplit("/", 1)[1] for r in moves[1:]}
    assert len(later) == 22 and later["en:base1-13"] == "Poliwrath-V1-BS13"
    assert later["en:sv03.5-133"] == "Eevee-V1-MEW133"


def test_an_old_catalogue_is_corrected_and_a_corrected_one_is_left_alone(tmp_path):
    conn = _catalogue(tmp_path)
    conn.execute("INSERT INTO cards(id,provider_id,set_id,name,set_name,collector_number,language,cardmarket_id,cardmarket_url)"
                 " VALUES ('en:svp-196','svp-196','svp','Charizard ex','SVP','196','en',821616,?)", (SVP + "V1-SVP196",))
    _product(conn, SVP + "V1-SVP196", "en:svp-196")
    _product(conn, SVP + "V2-SVP196", "en:svp-196")
    foreign = catalogue_corrections.load()[0]
    _product(conn, foreign["url"], foreign["card_id"])

    assert catalogue_corrections.apply(conn) == 4
    assert conn.execute("SELECT cardmarket_url FROM cards").fetchone()[0] == SVP + "V3-SVP196"
    linked = conn.execute("SELECT url,listing_image_url FROM cardmarket_expansion_products WHERE matched=1").fetchall()
    assert [tuple(r) for r in linked] == [(SVP + "V3-SVP196", "https://product-images.s3.cardmarket.com/51/SVP/821616/821616.jpg")]
    assert conn.execute("SELECT count(*) FROM cardmarket_expansion_products WHERE card_id IS NULL").fetchone()[0] == 2

    assert catalogue_corrections.apply(conn) == 0


def test_a_listing_linked_elsewhere_by_a_later_catalogue_is_kept(tmp_path):
    conn = _catalogue(tmp_path)
    foreign = catalogue_corrections.load()[0]
    _product(conn, foreign["url"], "ja:some-card")
    assert catalogue_corrections.apply(conn) == 0
    assert tuple(conn.execute("SELECT card_id,matched FROM cardmarket_expansion_products").fetchone()) == ("ja:some-card", 1)


MEP = "https://www.cardmarket.com/en/Pokemon/Products/Singles/MEP-Black-Star-Promos/"


def _photo(product):
    return f"https://product-images.s3.cardmarket.com/51/MEP/{product}/{product}.jpg"


def test_mep_120_gets_its_product_and_both_listings(tmp_path):
    """1 December 2026: MEP 120's address was gone from Cardmarket and it had no product."""
    from app.price_sources import product_id_for_url

    conn = _catalogue(tmp_path)
    conn.execute("INSERT INTO cards(id,provider_id,set_id,name,set_name,collector_number,language,cardmarket_url)"
                 " VALUES ('en:mep-120','mep-120','mep','Celebratory Fanfare','MEP','120','en',?)",
                 (MEP + "Celebratory-Fanfare-MEP120",))
    catalogue_corrections.apply(conn)

    card = conn.execute("SELECT cardmarket_url, cardmarket_id FROM cards WHERE id='en:mep-120'").fetchone()
    assert tuple(card) == (MEP + "Celebratory-Fanfare-V1-MEP120", 903004)
    listings = conn.execute("SELECT url FROM cardmarket_expansion_products WHERE card_id='en:mep-120' AND matched=1"
                            " ORDER BY url").fetchall()
    assert [r[0].rsplit("/", 1)[1] for r in listings] == ["Celebratory-Fanfare-V1-MEP120", "Celebratory-Fanfare-V2-MEP120"]
    assert product_id_for_url(conn, MEP + "Celebratory-Fanfare-V2-MEP120") == 914431

    assert catalogue_corrections.apply(conn) == 0


def test_a_listing_without_its_product_gets_its_photo_address(tmp_path):
    """MERGE1 linked MEP 111-117's V2 listings without a photo address, so no product."""
    from app.price_sources import product_id_for_url

    conn = _catalogue(tmp_path)
    conn.execute("INSERT INTO cards(id,provider_id,set_id,name,set_name,collector_number,language,cardmarket_id,cardmarket_url)"
                 " VALUES ('en:mep-111','mep-111','mep','Masquerain','MEP','111','en',921287,?)",
                 (MEP + "Masquerain-V1-MEP111",))
    _product(conn, MEP + "Masquerain-V1-MEP111", "en:mep-111")
    _product(conn, MEP + "Masquerain-V2-MEP111", "en:mep-111")
    assert product_id_for_url(conn, MEP + "Masquerain-V2-MEP111") is None

    assert catalogue_corrections.apply(conn) == 1
    assert product_id_for_url(conn, MEP + "Masquerain-V2-MEP111") == 921288
    assert conn.execute("SELECT count(*) FROM cardmarket_expansion_products").fetchone()[0] == 2
    assert catalogue_corrections.apply(conn) == 0


def test_a_card_that_already_has_a_product_is_not_relinked(tmp_path):
    conn = _catalogue(tmp_path)
    conn.execute("INSERT INTO cards(id,provider_id,set_id,name,set_name,collector_number,language,cardmarket_id,cardmarket_url)"
                 " VALUES ('en:mep-120','mep-120','mep','Celebratory Fanfare','MEP','120','en',1,?)",
                 (MEP + "Celebratory-Fanfare-MEP120",))
    catalogue_corrections.apply(conn)
    assert conn.execute("SELECT cardmarket_id FROM cards").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM cardmarket_expansion_products WHERE url LIKE '%V1-MEP120'").fetchone()[0] == 0


PRE = "https://www.cardmarket.com/en/Pokemon/Products/Singles/Prismatic-Evolutions/"


def test_a_card_cardmarket_never_linked_gets_its_listing_and_its_pattern(tmp_path):
    """7 December 2026: PRE 123 (Professor Elm) sits at a PRE124 address on Cardmarket,
    so it was never linked, had no price, and its Poké Ball pattern was not offered."""
    from app import pattern_products
    from app.cardmarket import variants_for_row

    conn = _catalogue(tmp_path)
    conn.execute("INSERT INTO cards(id,provider_id,set_id,name,set_name,collector_number,language,variants_json)"
                 " VALUES ('en:sv08.5-123','sv08.5-123','sv08.5',\"Professor's Research\",'Prismatic Evolutions',"
                 "'123','en','{\"normal\": true, \"reverse\": true}')")
    conn.execute("INSERT INTO cardmarket_expansion_products(url,expansion,name,source,matched,imported_at)"
                 " VALUES (?,'Prismatic-Evolutions',\"Professor's Research - Professor Elm (PRE 123)\",'crawl',0,'now')",
                 (PRE + "Professors-Research-Professor-Elm-PRE124",))
    pattern_products.apply_reviewed_file(conn)
    row = conn.execute("SELECT * FROM cards WHERE id='en:sv08.5-123'").fetchone()
    assert variants_for_row(conn, row) == []

    assert catalogue_corrections.apply(conn) == 2
    row = conn.execute("SELECT * FROM cards WHERE id='en:sv08.5-123'").fetchone()
    assert (row["cardmarket_url"], row["cardmarket_id"]) == (PRE + "Professors-Research-Professor-Elm-PRE124", 805517)
    assert [v["label"] for v in variants_for_row(conn, row)] == ["Normal", "Poké Ball pattern"]
    assert conn.execute("SELECT count(*) FROM cardmarket_expansion_products").fetchone()[0] == 1

    assert catalogue_corrections.apply(conn) == 0


def test_a_card_linked_since_is_left_alone(tmp_path):
    conn = _catalogue(tmp_path)
    conn.execute("INSERT INTO cards(id,provider_id,set_id,name,set_name,collector_number,language,cardmarket_url)"
                 " VALUES ('en:sv08.5-123','sv08.5-123','sv08.5','x','x','123','en',?)", (PRE + "Elsewhere",))
    catalogue_corrections.apply(conn)
    assert conn.execute("SELECT cardmarket_url FROM cards").fetchone()[0] == PRE + "Elsewhere"
