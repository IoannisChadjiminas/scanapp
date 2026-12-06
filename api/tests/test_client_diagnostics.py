import logging

from app.client_diagnostics import phone_diagnostic_lines
from app.routes.scans import router


def test_scan_and_diagnostics_routes_are_both_registered():
    paths = {getattr(route, "path", None) for route in router.routes}
    assert "/scans" in paths
    assert "/diagnostics" in paths


def test_phone_events_keep_timings_and_drop_private_fields(caplog):
    lines = phone_diagnostic_lines(
        {
            "events": [
                {
                    "time": "2026-10-06T09:12:38Z",
                    "event": "scan.result",
                    "scan": "1791277942882276-2",
                    "status": "printingAmbiguous",
                    "server_scan": "8e0c8602-d522-4899-a451-355b98d95fe7",
                    "cardmarket_url": "https://www.cardmarket.com/secret",
                    "ocr": "Gardevoir",
                    "server_timings": {"ocr_ms": 1922.94, "note": "drop me"},
                },
                {"event": "bad event"},
                "not-an-event",
            ]
        }
    )
    assert lines == [
        "phone event=scan.result scan=1791277942882276-2 status=printingAmbiguous "
        "server_scan=8e0c8602-d522-4899-a451-355b98d95fe7 server_timings=ocr_ms:1922.94"
    ]
    assert "cardmarket.com" not in lines[0]
    assert "Gardevoir" not in lines[0]
    with caplog.at_level(logging.INFO, logger="scan.diagnostics"):
        logging.getLogger("scan.diagnostics").info("%s", lines[0])
    assert "event=scan.result" in caplog.text


def test_phone_events_reject_a_huge_batch():
    try:
        phone_diagnostic_lines({"events": [{"event": "camera.opened"}] * 41})
    except ValueError as exc:
        assert "short list" in str(exc)
    else:
        raise AssertionError("expected a short-list rejection")


def test_phone_encode_event_keeps_quality_and_codec():
    lines = phone_diagnostic_lines({"events": [{"event": "encode.done", "scan": "s1", "elapsed_ms": 410,
                                                "bytes": 812345, "quality": 85, "codec": "native"}]})
    assert lines == ["phone event=encode.done scan=s1 elapsed_ms=410 bytes=812345 quality=85 codec=native"]


def test_outline_stats_are_kept():
    lines = phone_diagnostic_lines({"events": [{
        "event": "outline.stats", "frames": 42, "found": 30, "fps": 5.3, "detect_ms": 3.4,
    }]})
    assert lines == ["phone event=outline.stats frames=42 found=30 fps=5.3 detect_ms=3.4"]


def test_outline_numbers_reject_text_and_flags():
    lines = phone_diagnostic_lines({"events": [{
        "event": "outline.stats", "fps": "fast", "detect_ms": True, "frames": 1.5,
    }]})
    assert lines == ["phone event=outline.stats"]


def test_auto_wait_breakdown_is_kept():
    lines = phone_diagnostic_lines({"events": [{
        "event": "auto.wait", "wait_ms": 940, "missed_ms": 410, "steady_ms": 250, "focus_ms": 180,
        "held_ms": 100, "looks": 28, "found": 17,
    }]})
    assert lines == ["phone event=auto.wait found=17 wait_ms=940 missed_ms=410 steady_ms=250 "
                     "focus_ms=180 held_ms=100 looks=28"]


def test_camera_opened_keeps_the_app_build_only():
    lines = phone_diagnostic_lines({"events": [
        {"event": "camera.opened", "build": "1.0.0+51"},
        {"event": "camera.opened", "build": "1.0 <script>"},
    ]})
    assert lines == ["phone event=camera.opened build=1.0.0+51", "phone event=camera.opened"]


def test_auto_stuck_keeps_the_slab_holder_flag():
    lines = phone_diagnostic_lines({"events": [
        {"event": "auto.stuck", "found": 9, "wait_ms": 3000, "holder": 1, "coasted": 2},
    ]})
    assert lines == ["phone event=auto.stuck found=9 wait_ms=3000 holder=1 coasted=2"]


def test_auto_stuck_keeps_the_held_back_and_shape_fields():
    lines = phone_diagnostic_lines({"events": [
        {"event": "auto.stuck", "wait_ms": 3000, "same_ms": 2800, "busy_ms": 0, "jumps": 6, "ratio": 72},
    ]})
    assert lines == ["phone event=auto.stuck wait_ms=3000 same_ms=2800 busy_ms=0 jumps=6 ratio=72"]


def test_print_gap_is_kept_on_auto_events():
    lines = phone_diagnostic_lines({"events": [
        {"event": "auto.same", "print_gap": 3.4},
        {"event": "auto.wait", "wait_ms": 900, "print_gap": 12},
    ]})
    assert lines == ["phone event=auto.same print_gap=3.4", "phone event=auto.wait wait_ms=900 print_gap=12"]


def test_phone_provisional_and_index_fields_are_kept():
    lines = phone_diagnostic_lines({"events": [
        {"event": "phone_provisional.decided", "scan": "s1", "card": "en:sv04-159", "reason": "one",
         "ms_after_shutter": 1662},
        {"event": "phone_provisional.final", "scan": "s1", "provisional": "en:sv04-159",
         "final": "en:sv04-159", "agree": True},
        {"event": "on_phone_index.search", "scan": "s1", "state": "ready", "native_ms": 18.4,
         "round_trip_ms": 26, "shutter_to_done_ms": 1509, "text_name": True, "text_number": False},
        {"event": "on_phone_index.load", "ok": True, "kind": "f16", "rows": 43695, "load_ms": 139.5},
        {"event": "footer_full.used", "scan": "s1", "state": "added", "elapsed_ms": 1023, "extra_wait_ms": 123},
    ]})
    assert lines == [
        "phone event=phone_provisional.decided scan=s1 card=en:sv04-159 reason=one ms_after_shutter=1662",
        "phone event=phone_provisional.final scan=s1 provisional=en:sv04-159 final=en:sv04-159 agree=true",
        "phone event=on_phone_index.search scan=s1 state=ready native_ms=18.4 round_trip_ms=26 "
        "shutter_to_done_ms=1509 text_name=true text_number=false",
        "phone event=on_phone_index.load kind=f16 rows=43695 load_ms=139.5 ok=true",
        "phone event=footer_full.used scan=s1 elapsed_ms=1023 state=added extra_wait_ms=123",
    ]


def test_name_and_number_never_carry_card_text():
    lines = phone_diagnostic_lines({"events": [
        {"event": "client_text.done", "scan": "s1", "name": "Charizard ex", "number": "199/165",
         "card": "Charizard ex 199/165", "reason": "free text with spaces"},
    ]})
    assert lines == ["phone event=client_text.done scan=s1"]


def test_card_index_download_diagnostics_accept_bounded_version_and_size():
    version = 'a' * 64
    lines = phone_diagnostic_lines({'events': [{'event': 'card_index.download',
        'state': 'ready', 'version': version, 'bytes': 35_000_000,
        'elapsed_ms': 1234, 'installed_age_days': 3}]})
    assert f'version={version}' in lines[0]
    assert 'bytes=35000000' in lines[0]
    assert 'installed_age_days=3' in lines[0]
    assert 'version=' not in phone_diagnostic_lines({'events': [
        {'event': 'card_index.download', 'version': 'private-value'}]})[0]


def test_scan_box_test_fields_are_kept_only_as_booleans():
    lines = phone_diagnostic_lines({"events": [
        {"event": "queue.enqueued", "scan": "s1", "queued": 1, "outline_shown": False},
        {"event": "camera.opened", "plain_frame": True},
        {"event": "queue.enqueued", "scan": "s2", "outline_shown": "yes", "plain_frame": 1},
    ]})
    assert lines == [
        "phone event=queue.enqueued scan=s1 queued=1 outline_shown=false",
        "phone event=camera.opened plain_frame=true",
        "phone event=queue.enqueued scan=s2",
    ]
