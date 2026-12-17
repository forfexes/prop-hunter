"""Offline tests for the bundled original-photo pre-check. No network, no Telegram."""
from copy import deepcopy
import io
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from prop_hunter_original_media_batch import apply_batch, preflight
from prop_hunter_original_media_repair import PENDING, digest

CHAT = "-10012345"
PNG = b"\x89PNG\r\n\x1a\n" + b"batch-test-payload"


def card(mid, key, league="NHL"):
    meta = {"player": "Skater " + key, "market": "points Under 1", "game": "A @ B"}
    return ({"chat_id": CHAT, "message_id": mid, "media_type": "photo", "card_kind": "single",
             "pick_keys": [key], "text": "A – B " + key + "\n" + PENDING + "\n@prophunter",
             "image_pick": dict(meta, source_sport=league, sport=league,
                                _verified_nfl_nhl_master_photo_v1=True)},
            dict(meta, dedup_key=key, result="win", actual_value=0, settlement_source="x",
                 settled_at="2026-12-13", profit=0.44))


def history(n=2):
    pairs = [card(3100 + i, "p%d" % i) for i in range(n)]
    return [{"cards": [c for c, _ in pairs], "picks": [p for _, p in pairs]}]


def caption(hist, i):
    return hist[0]["cards"][i]["text"].replace(PENDING, "🏁 Auswertung: Gewonnen")


def items(hist, n):
    return [{"target": "%s:%s" % (CHAT, hist[0]["cards"][i]["message_id"]),
             "caption_sha": digest(caption(hist, i).encode())} for i in range(n)]


def renderer(pick, text):
    return PNG + pick["player"].encode()


def ok_post():
    def post(url, **kw):
        media = json.loads(kw["data"]["media"])
        return SimpleNamespace(status_code=200, json=lambda: {"ok": True, "result": {
            "chat": {"id": int(kw["data"]["chat_id"])}, "message_id": int(kw["data"]["message_id"]),
            "caption": media["caption"], "photo": [{"file_id": "n"}]}})
    return Mock(side_effect=post)


def test_records_bind_outcome_chat_message_text_caption_and_image():
    h = history()
    records, digest_, prepared = preflight(h, items(h, 2), renderer)
    assert [r["message_id"] for r in records] == ["3100", "3101"]
    for r, c in zip(records, h[0]["cards"]):
        assert r["chat_id"] == CHAT and r["outcome"] == "win"
        assert r["existing_text_sha"] == digest(c["text"].encode())
        assert len(r["png_sha"]) == len(r["original_sha"]) == 64
    assert records[0]["png_sha"] != records[1]["png_sha"]
    # any change of one bound field changes the batch digest
    for field, value in (("outcome", "loss"), ("png_sha", "0" * 64), ("message_id", "9")):
        changed = deepcopy(records); changed[0][field] = value
        with pytest.raises(ValueError, match="approval"):
            apply_batch(prepared, changed, digest_, "offline", ok_post(), io.StringIO())


def test_dry_run_never_posts_and_digest_is_stable():
    h = history()
    a = preflight(h, items(h, 2), renderer)[1]
    b = preflight(deepcopy(h), items(h, 2), renderer)[1]
    assert a == b
    changed = deepcopy(h); changed[0]["cards"][0]["text"] += " edited"
    with pytest.raises(ValueError, match="live caption"):
        preflight(changed, items(h, 2), renderer)


def test_any_unsafe_card_aborts_the_whole_batch_before_rendering_more():
    h = history(3)
    h[0]["cards"][1]["image_pick"].pop("_verified_nfl_nhl_master_photo_v1")
    seen = Mock(side_effect=renderer)
    with pytest.raises(ValueError, match="provenance"):
        preflight(h, items(h, 3), seen)
    assert seen.call_count == 1  # card 0 only; nothing after the failing card
    h = history(3)
    with pytest.raises(ValueError):
        preflight(h, items(h, 3) + items(h, 3), renderer)  # >5 and duplicates
    with pytest.raises(ValueError):
        preflight(h, [items(h, 1)[0], items(h, 1)[0]], renderer)  # duplicate target
    with pytest.raises(ValueError):
        preflight(h, [{"target": "%s:3100" % CHAT, "caption_sha": "x"}], renderer)


def test_apply_requires_exact_approval_and_stops_at_first_failure_without_retry():
    h = history(3)
    records, digest_, prepared = preflight(h, items(h, 3), renderer)
    post = ok_post()
    with pytest.raises(ValueError, match="approval"):
        apply_batch(prepared, records, "wrong", "offline", post, io.StringIO())
    with pytest.raises(ValueError):
        apply_batch(prepared, records, digest_, "", post, io.StringIO())
    post.assert_not_called()
    good = ok_post().side_effect
    calls = []

    def flaky(url, **kw):
        calls.append(kw["data"]["message_id"])
        if len(calls) == 2:
            raise TimeoutError("secret-token-in-url")
        return good(url, **kw)
    receipt = io.StringIO()
    result = apply_batch(prepared, records, digest_, "offline", Mock(side_effect=flaky), receipt)
    assert result == {"confirmed": 1, "stopped_at": 1}
    assert calls == ["3100", "3101"]  # third card untouched, no retry
    text = receipt.getvalue()
    assert "secret" not in text and CHAT not in text and "3100" not in text
    assert all(set(json.loads(line)) == {"png_sha", "confirmed"} for line in text.splitlines())


def test_full_batch_confirms_every_card_once():
    h = history(2)
    records, digest_, prepared = preflight(h, items(h, 2), renderer)
    post = ok_post()
    assert apply_batch(prepared, records, digest_, "offline", post, io.StringIO()) == {
        "confirmed": 2, "stopped_at": None}
    assert post.call_count == 2
