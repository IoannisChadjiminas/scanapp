"""Scans get a price from the nightly file or TCGdex before any listing read."""

import json
import time

import httpx
import pytest

from app import price_sources
from app.cardmarket import write_snapshot
from app.config import Settings, get_settings
from app.db import connect, init_catalog
from app.price_sources import best_prices, import_guide, refresh_tcgdex

URL = "https://www.cardmarket.com/en/Pokemon/Products/Singles/Base-Set/Pikachu"
GUIDE = {
    "version": 1,
    "createdAt": "2026-10-08T02:51:56+0200",
    "priceGuides": [
        {"idProduct": 100, "avg": 5.0, "low": 3.5, "trend": 4.2, "avg7": 4.0,
         "avg-holo": None, "low-holo": 9.0, "trend-holo": 12.0, "avg7-holo": 11.0},
        {"idProduct": 101, "avg": None, "low": None, "trend": None, "avg7": None},
    ],
}


def _catalog(tmp_path):
    conn = connect(tmp_path / "catalog.sqlite")
    init_catalog(conn)
    return conn


def _card(conn, card_id, *, product=None, variants=None, language="en", url=None):
    conn.execute(
        "INSERT INTO cards (id, provider_id, name, set_id, set_name, collector_number, language,"
        " variants_json, cardmarket_id, cardmarket_url) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (card_id, card_id, "Pikachu", "base1", "Base Set", "58", language,
         json.dumps(variants or {"normal": True}), product, url),
    )
    conn.commit()


def _labels(prices):
    return {price["label"]: price["amount"] for price in prices}


def test_guide_prices_are_tagged_with_source_and_date(tmp_path):
    conn = _catalog(tmp_path)
    _card(conn, "en:a", product=100)
    import_guide(conn, GUIDE)
    prices = best_prices(conn, "en:a", None)
    assert _labels(prices) == {"From": 3.5, "Trend": 4.2, "7-day": 4.0, "Average": 5.0}
    assert {p["source"] for p in prices} == {"cardmarket_file"}
    assert prices[0]["as_of"] == "2026-10-08T00:51:56Z"
    assert not prices[0]["stale"]


def test_reverse_only_printing_uses_the_holo_columns(tmp_path):
    conn = _catalog(tmp_path)
    _card(conn, "en:b", product=100, variants={"normal": False, "reverse": True})
    import_guide(conn, GUIDE)
    assert _labels(best_prices(conn, "en:b", None))["Trend"] == 12.0


def test_holo_rare_uses_the_plain_columns(tmp_path):
    # Umbreon ex (sv08.5-060) is holo only and has no reverse holo, so the
    # -holo figures are not its price.
    conn = _catalog(tmp_path)
    _card(conn, "en:b", product=100, variants={"normal": False, "holo": True, "reverse": False})
    import_guide(conn, GUIDE)
    assert _labels(best_prices(conn, "en:b", None))["Trend"] == 4.2


def test_product_with_only_empty_values_has_no_price(tmp_path):
    conn = _catalog(tmp_path)
    _card(conn, "en:c", product=101)
    import_guide(conn, GUIDE)
    assert best_prices(conn, "en:c", None) == []


def test_a_fresh_listing_sample_beats_the_file(tmp_path):
    conn = _catalog(tmp_path)
    _card(conn, "en:a", product=100, url=URL)
    import_guide(conn, GUIDE)
    write_snapshot(conn, URL, [{"label": "From", "amount": 2.0, "currency": "EUR"}])
    prices = best_prices(conn, "en:a", URL)
    assert prices[0]["source"] == "live" and prices[0]["amount"] == 2.0
    assert not prices[0]["stale"]


def test_an_old_listing_sample_loses_to_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "cardmarket_fresh_by_value", False)
    conn = _catalog(tmp_path)
    _card(conn, "en:a", product=100, url=URL)
    import_guide(conn, GUIDE)
    write_snapshot(conn, URL, [{"label": "From", "amount": 2.0, "currency": "EUR"}])
    monkeypatch.setattr("app.cardmarket_queue.fresh_seconds", lambda: 0)
    time.sleep(1.1)
    assert {p["source"] for p in best_prices(conn, "en:a", URL)} == {"cardmarket_file"}


def test_an_old_listing_sample_is_the_last_resort(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "cardmarket_fresh_by_value", False)
    conn = _catalog(tmp_path)
    _card(conn, "en:a", product=None, url=URL)
    write_snapshot(conn, URL, [{"label": "From", "amount": 2.0, "currency": "EUR"}])
    monkeypatch.setattr("app.cardmarket_queue.fresh_seconds", lambda: 0)
    time.sleep(1.1)
    prices = best_prices(conn, "en:a", URL)
    assert prices[0]["source"] == "live" and prices[0]["stale"]


def test_tcgdex_cardmarket_then_tcgplayer(tmp_path):
    conn = _catalog(tmp_path)
    _card(conn, "en:d", variants={"normal": True, "reverse": True})
    conn.execute(
        "INSERT INTO tcgdex_prices VALUES (?,?,?,?)",
        ("en:d", json.dumps({"unit": "EUR", "trend": 1.5, "low": 0.9, "updated": "2026-10-08T01:00:00Z"}),
         json.dumps({"unit": "USD", "normal": {"marketPrice": 2.25, "lowPrice": 1.0}}), "x"),
    )
    prices = best_prices(conn, "en:d", None)
    assert {p["source"] for p in prices} == {"tcgdex"} and _labels(prices)["Trend"] == 1.5

    conn.execute("UPDATE tcgdex_prices SET cardmarket_json = '{}'")
    prices = best_prices(conn, "en:d", None)
    assert {p["source"] for p in prices} == {"tcgplayer"}
    assert _labels(prices) == {"Market": 2.25, "Low": 1.0}
    assert {p["currency"] for p in prices} == {"USD"}


def test_a_much_smaller_file_is_refused(tmp_path):
    conn = _catalog(tmp_path)
    big = {**GUIDE, "priceGuides": [{"idProduct": i, "trend": 1.0} for i in range(10)]}
    import_guide(conn, big)
    with pytest.raises(ValueError):
        import_guide(conn, {**GUIDE, "priceGuides": big["priceGuides"][:2]})
    assert conn.execute("SELECT COUNT(*) FROM cardmarket_guide").fetchone()[0] == 10


def test_a_new_file_replaces_the_old_without_leaving_stale_rows(tmp_path):
    conn = _catalog(tmp_path)
    import_guide(conn, GUIDE)
    newer = {**GUIDE, "createdAt": "2026-10-09T02:51:56+0200",
             "priceGuides": [{"idProduct": 100, "trend": 7.0}, {"idProduct": 102, "trend": 1.0}]}
    import_guide(conn, newer)
    ids = {r[0] for r in conn.execute("SELECT id_product FROM cardmarket_guide")}
    assert ids == {100, 102}


def test_not_a_price_guide_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        import_guide(_catalog(tmp_path), {"hello": "world"})


def test_tcgdex_refresh_covers_only_cards_the_file_misses(tmp_path, monkeypatch):
    conn = _catalog(tmp_path)
    _card(conn, "en:a", product=100)
    _card(conn, "en:e", product=None)
    import_guide(conn, GUIDE)
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(200, json={"pricing": {"cardmarket": {"trend": 3.0, "unit": "EUR"}}})

    real = httpx.Client
    monkeypatch.setattr(price_sources.httpx, "Client",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    settings = Settings(tcgdex_prices_batch=10, tcgdex_prices_gap_s=0)
    assert refresh_tcgdex(conn, settings, sleep=lambda _s: None) == 1
    assert seen == ["/v2/en/cards/e"]
    assert {p["source"] for p in best_prices(conn, "en:e", None)} == {"tcgdex"}


def test_tcgdex_refresh_reads_cards_from_the_catalogue_connection(tmp_path, monkeypatch):
    # With the cloud catalogue the cards exist only on the serving connection;
    # the job's own connection to the file holds the price tables and no cards.
    own = _catalog(tmp_path)
    serving = connect(tmp_path / "serving.sqlite")
    init_catalog(serving)
    _card(serving, "en:a", product=100)
    _card(serving, "en:e", product=None)
    _card(serving, "en:fresh", product=None)
    import_guide(own, GUIDE)
    with own:
        own.execute("INSERT INTO tcgdex_prices (card_id, cardmarket_json, tcgplayer_json, fetched_at)"
                    " VALUES ('en:fresh', '{}', '{}', '2026-10-07T00:00:00Z')")
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(200, json={"pricing": {"cardmarket": {"trend": 3.0, "unit": "EUR"}}})

    real = httpx.Client
    monkeypatch.setattr(price_sources.httpx, "Client",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    settings = Settings(tcgdex_prices_batch=10, tcgdex_prices_gap_s=0)
    assert refresh_tcgdex(own, settings, catalog=serving, sleep=lambda _s: None) == 2
    assert seen == ["/v2/en/cards/e", "/v2/en/cards/fresh"]
    stored = {r[0] for r in own.execute("SELECT card_id FROM tcgdex_prices")}
    assert stored == {"en:e", "en:fresh"}


def test_tiers_make_cheap_cards_fresh_for_longer():
    settings = Settings()
    assert price_sources.tier_window(settings, 0.5) == 6 * 86400
    assert price_sources.tier_window(settings, 4.2) == 2 * 86400
    assert price_sources.tier_window(settings, 50) == 86400
    assert price_sources.tier_window(settings, 300) == 86400
    assert price_sources.tier_window(settings, None) is None
    assert price_sources.tier_window(Settings(cardmarket_fresh_by_value=False), 0.5) is None


def test_bad_tier_text_is_ignored():
    assert price_sources.parse_tiers("x:1,5:abc,3:60,*:10") == [(3.0, 60), (None, 10)]


def test_fresh_window_follows_the_trend_of_the_product(tmp_path):
    conn = _catalog(tmp_path)
    _card(conn, "en:a", product=100, url=URL)
    import_guide(conn, GUIDE)
    assert price_sources.trend_for_url(conn, URL) == 4.2
    assert price_sources.fresh_window(conn, URL) == 2 * 86400
    assert price_sources.fresh_window(conn, "https://example.test/none") == Settings().cardmarket_price_fresh_minutes * 60


def test_a_day_old_sample_of_a_cheap_card_is_still_live(tmp_path, monkeypatch):
    conn = _catalog(tmp_path)
    _card(conn, "en:a", product=100, url=URL)
    import_guide(conn, GUIDE)
    write_snapshot(conn, URL, [{"label": "From", "amount": 2.0, "currency": "EUR"}])
    # Fifteen minutes is the plain window; a 4 EUR card gets a day.
    monkeypatch.setattr("app.cardmarket_queue.fresh_seconds", lambda: 0)
    prices = best_prices(conn, "en:a", URL)
    assert prices[0]["source"] == "live" and not prices[0]["stale"]


def test_parallel_read_follows_the_value_tier_not_a_flat_floor(tmp_path, monkeypatch):
    from app.cardmarket_queue import schedule_scan_parallel_read

    settings = get_settings()
    monkeypatch.setattr(settings, "scan_price_server_read", "parallel")
    monkeypatch.setattr(settings, "scan_price_server_read_daily_pages", 10)
    conn = _catalog(tmp_path)
    _card(conn, "en:a", product=100, url=URL)
    import_guide(conn, {**GUIDE, "priceGuides": [{"idProduct": 100, "trend": 0.4}]})
    # A cheap card with no read yet is read once.
    assert schedule_scan_parallel_read(conn, status="matched", url=URL) is not None
    # One read inside its six days is not repeated.
    write_snapshot(conn, URL, [{"label": "From", "amount": 0.4, "currency": "EUR"}])
    assert schedule_scan_parallel_read(conn, status="matched", url=URL) is None
    # The old flat floor still works when someone sets it.
    monkeypatch.setattr(settings, "scan_price_server_read_min_trend", 2.0)
    (tmp_path / "b").mkdir()
    other = _catalog(tmp_path / "b")
    _card(other, "en:a", product=100, url=URL)
    import_guide(other, {**GUIDE, "priceGuides": [{"idProduct": 100, "trend": 0.4}]})
    assert schedule_scan_parallel_read(other, status="matched", url=URL) is None


def test_first_price_event_passes_the_allow_list():
    from app.client_diagnostics import phone_diagnostic_lines

    lines = phone_diagnostic_lines({"events": [{
        "event": "price.first_shown", "scan": "abc123", "elapsed_ms": 420,
        "price_source": "cardmarket_file", "stored": False, "guessed": True,
        "url": "https://secret.example/x", "card_name": "Pikachu",
    }]})
    assert lines == ["phone event=price.first_shown scan=abc123 elapsed_ms=420 "
                     "stored=false guessed=true price_source=cardmarket_file"]


def test_preview_candidates_carry_set_number_and_a_stored_price(tmp_path):
    from app.recognition.pipeline import _preview_candidates

    conn = _catalog(tmp_path)
    _card(conn, "en:a", product=100, url=URL)
    import_guide(conn, GUIDE)
    [preview] = _preview_candidates(conn, ["en:a", "missing"])
    assert preview["card_id"] == "en:a"
    assert preview["set_name"] == "Base Set"
    assert preview["collector_number"] == "58"
    assert preview["language"] == "en"
    assert preview["cardmarket_url"] == URL
    assert {p["source"] for p in preview["cardmarket_prices"]} == {"cardmarket_file"}


def test_price_response_carries_the_price_file_trend(tmp_path):
    from app.cardmarket_queue import prices_payload

    conn = _catalog(tmp_path)
    _card(conn, "en:a", product=100, url=URL)
    import_guide(conn, GUIDE)
    payload = prices_payload(conn, URL)
    assert payload["guide_trend"] == 4.2
    assert payload["guide_trend_at"]
    other = prices_payload(conn, "https://www.cardmarket.com/en/Pokemon/Products/Singles/X/None")
    assert other["guide_trend"] is None


def test_reverse_holo_choice_reads_only_the_holo_columns(tmp_path):
    conn = _catalog(tmp_path)
    _card(conn, "en:r", product=100, variants={"normal": True, "reverse": True})
    import_guide(conn, GUIDE)
    picked = price_sources.scan_finishes(conn, "en:r")
    assert picked["finishes"] == ["normal", "reverse"]
    assert _labels(picked["reverse_holo_prices"]) == {"From": 9.0, "Trend": 12.0, "7-day": 11.0}
    # The plain price is still the normal print.
    assert _labels(best_prices(conn, "en:r", None))["Trend"] == 4.2


def test_holo_rare_offers_holo_and_reverse(tmp_path):
    conn = _catalog(tmp_path)
    _card(conn, "en:h", product=100, variants={"normal": False, "holo": True, "reverse": True})
    import_guide(conn, GUIDE)
    assert price_sources.scan_finishes(conn, "en:h")["finishes"] == ["holo", "reverse"]


def test_one_finish_offers_no_choice(tmp_path):
    conn = _catalog(tmp_path)
    _card(conn, "en:n", product=100, variants={"normal": True, "reverse": False})
    _card(conn, "en:o", product=100, variants={"normal": False, "reverse": True})
    import_guide(conn, GUIDE)
    for card in ("en:n", "en:o"):
        assert price_sources.scan_finishes(conn, card) == {"finishes": [], "reverse_holo_prices": []}


def test_reverse_prices_never_fall_back_to_normal_sales(tmp_path):
    conn = _catalog(tmp_path)
    _card(conn, "en:p", product=100, variants={"normal": True, "reverse": True})
    import_guide(conn, {**GUIDE, "priceGuides": [
        {"idProduct": 100, "low": 3.5, "trend": 4.2, "avg7": 4.0},
    ]})
    assert price_sources.reverse_holo_prices(conn, "en:p") == []


def test_reverse_holo_listing_url_reads_the_reverse_trend(tmp_path):
    conn = _catalog(tmp_path)
    _card(conn, "en:r", product=100, variants={"normal": True, "reverse": True}, url=URL)
    import_guide(conn, GUIDE)
    assert price_sources.guide_trend_for_url(conn, URL)[0] == 4.2
    assert price_sources.guide_trend_for_url(conn, URL + "?isReverseHolo=Y")[0] == 12.0
    assert price_sources.trend_for_url(conn, URL + "?isReverseHolo=Y&language=1") == 12.0


def test_a_scan_carries_the_listing_stored_under_the_phone_filters(tmp_path):
    from app.price_sources import scan_listings

    conn = _catalog(tmp_path)
    filters = {"language": "1", "minCondition": "2"}
    write_snapshot(
        conn, URL, [{"label": "NM · English", "amount": 2.0, "currency": "EUR"}], filters=filters
    )
    # The bare URL a card carries finds no sample of its own.
    assert best_prices(conn, "none", URL) == []
    listings = scan_listings(conn, [URL, None, URL + "?language=1"])
    assert len(listings) == 1
    assert listings[0]["url"] == URL + "?language=1&minCondition=2"
    assert listings[0]["prices"][0]["amount"] == 2.0
    assert listings[0]["freshness"] == "fresh"
    assert "webview_enabled" in listings[0]
    json.dumps(listings)


def test_a_scan_carries_no_listing_for_another_product_or_none(tmp_path):
    from app.price_sources import scan_listings

    conn = _catalog(tmp_path)
    write_snapshot(conn, URL, [{"label": "From", "amount": 2.0, "currency": "EUR"}])
    assert scan_listings(conn, [URL + "-V2"]) == []
    assert scan_listings(conn, []) == []
    assert scan_listings(conn, [None]) == []


def test_scan_listing_urls_take_the_shown_cards(tmp_path):
    from types import SimpleNamespace as NS

    from app.price_sources import scan_listing_urls

    response = NS(
        printing_review=NS(plausible_printings=[NS(cardmarket_url="a"), NS(cardmarket_url="b")]),
        suggestions=[
            NS(cardmarket_url="c", cardmarket_variants=[NS(url="c1"), NS(url="c2")]),
            NS(cardmarket_url="d"),
        ],
    )
    assert scan_listing_urls(response) == ["a", "b", "c", "c1"]
    assert scan_listing_urls(NS(printing_review=None, suggestions=[])) == []


V2 = URL + "-V2"
PHOTO = "https://product-images.s3.cardmarket.com/51/BS/{0}/{0}.jpg"


def _listing(conn, url, *, image=None):
    conn.execute(
        "INSERT INTO cardmarket_expansion_products (url, expansion, name, source, imported_at,"
        " listing_image_url) VALUES (?, 'Base-Set', 'Pikachu', 'test', '2026-11-19', ?)",
        (url, image),
    )
    conn.commit()


def test_another_listing_gets_its_own_row_of_the_price_file(tmp_path):
    from app.cardmarket_queue import prices_payload

    conn = _catalog(tmp_path)
    _card(conn, "en:a", product=100, url=URL)
    guide = json.loads(json.dumps(GUIDE))
    guide["priceGuides"].append(
        {"idProduct": 777, "avg": 30.0, "low": 20.0, "trend": 25.5, "avg7": 24.0}
    )
    import_guide(conn, guide)
    # Known by URL only: no product number, so no trend.
    _listing(conn, V2)
    assert price_sources.product_id_for_url(conn, V2) is None
    assert prices_payload(conn, V2)["guide_trend"] is None
    # Its stored photo address names the product.
    conn.execute(
        "UPDATE cardmarket_expansion_products SET listing_image_url = ? WHERE url = ?",
        (PHOTO.format(777), V2),
    )
    assert price_sources.product_id_for_url(conn, V2) == 777
    assert price_sources.trend_for_url(conn, V2 + "?language=1&minCondition=2") == 25.5
    assert prices_payload(conn, V2)["guide_trend"] == 25.5
    # The card's main listing keeps its own number and trend.
    assert price_sources.product_id_for_url(conn, URL) == 100
    assert price_sources.trend_for_url(conn, URL) == 4.2


def test_a_read_page_gives_a_known_listing_its_product_number(tmp_path):
    from app.cardmarket import listing_product_id, remember_listing_product

    conn = _catalog(tmp_path)
    _listing(conn, V2)
    assert listing_product_id("https://static.cardmarket.com/img/placeholder.png") is None
    assert listing_product_id(PHOTO.format(777)) == 777
    # A photo of another shape, or of another host, is not a product number.
    assert listing_product_id("https://product-images.s3.cardmarket.com/51/BS/777/778.jpg") is None
    remember_listing_product(conn, V2 + "?language=1", "not a photo")
    assert price_sources.product_id_for_url(conn, V2) is None
    remember_listing_product(conn, V2 + "?language=1", PHOTO.format(777))
    assert price_sources.product_id_for_url(conn, V2) == 777
    # The listing's shown photo is left alone.
    row = conn.execute(
        "SELECT listing_image_url FROM cardmarket_expansion_products WHERE url = ?", (V2,)
    ).fetchone()
    assert row["listing_image_url"] is None
    # A listing the catalogue does not know is not added.
    remember_listing_product(conn, URL + "-V9", PHOTO.format(999))
    assert conn.execute("SELECT COUNT(*) FROM cardmarket_expansion_products").fetchone()[0] == 1


BROKEN = {
    **GUIDE,
    "priceGuides": [
        # Cardmarket's own figures for a card that sells for tens of euros.
        {"idProduct": 100, "avg": 55.18, "low": 9.98, "trend": 0.02, "avg7": 47.86, "avg30": 97.57,
         "low-holo": 9.0, "trend-holo": 12.0, "avg7-holo": 11.0},
        # Cheap against its week, but above half its lowest listing: kept.
        {"idProduct": 101, "low": 3.0, "trend": 2.0, "avg7": 20.0},
    ],
}


def test_a_broken_trend_is_replaced_by_the_seven_day_average(tmp_path):
    conn = _catalog(tmp_path)
    _card(conn, "en:a", product=100, url=URL)
    _card(conn, "en:b", product=101)
    import_guide(conn, BROKEN)
    prices = best_prices(conn, "en:a", None)
    assert _labels(prices) == {"From": 9.98, "Trend": 47.86, "7-day": 47.86, "30-day": 97.57, "Average": 55.18}
    assert {p["source"] for p in prices} == {"cardmarket_file_avg7"}
    assert price_sources.guide_trend_for_url(conn, URL)[0] == 47.86
    assert price_sources.guide_trend_source_for_url(conn, URL) == "cardmarket_file_avg7"
    # The reverse holo trend was sound, and stays the trend.
    assert price_sources.guide_trend_for_url(conn, URL + "?isReverseHolo=Y")[0] == 12.0
    assert price_sources.guide_trend_source_for_url(conn, URL + "?isReverseHolo=Y") == "cardmarket_file"
    kept = best_prices(conn, "en:b", None)
    assert _labels(kept)["Trend"] == 2.0
    assert {p["source"] for p in kept} == {"cardmarket_file"}


def test_a_trend_that_recovers_is_the_trend_again(tmp_path):
    conn = _catalog(tmp_path)
    _card(conn, "en:a", product=100)
    import_guide(conn, BROKEN)
    import_guide(conn, {**GUIDE, "createdAt": "2026-10-09T02:51:56+0200"})
    prices = best_prices(conn, "en:a", None)
    assert _labels(prices)["Trend"] == 4.2
    assert {p["source"] for p in prices} == {"cardmarket_file"}


def test_a_reverse_holo_never_borrows_the_normal_prints_averages(tmp_path):
    conn = _catalog(tmp_path)
    _card(conn, "en:r", product=100, variants={"normal": True, "reverse": True})
    import_guide(conn, {**GUIDE, "priceGuides": [
        {"idProduct": 100, "low": 1.0, "trend": 2.0, "avg": 3.0, "avg1": 4.0, "avg7": 5.0, "avg30": 6.0,
         "low-holo": 11.0, "trend-holo": 12.0, "avg1-holo": 14.0},
    ]})
    reverse = price_sources.scan_finishes(conn, "en:r")["reverse_holo_prices"]
    assert _labels(reverse) == {"From": 11.0, "Trend": 12.0, "1-day": 14.0}
    assert _labels(best_prices(conn, "en:r", None))["30-day"] == 6.0
