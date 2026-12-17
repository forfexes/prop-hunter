from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from prop_hunter_original_media_repair import prepare, apply, digest, PENDING

TARGET = "-10012345:3109"
PNG = b"\x89PNG\r\n\x1a\n" + b"verified-test-payload"
CAPTION = "Team A – Team B\n🏁 Auswertung: Gewonnen\n@prophunter"
CAPTION_SHA = digest(CAPTION.encode())
META = {"player": "Test Skater", "market": "points Under 1", "game": "Team A @ Team B"}
ENTRY = [{"cards":[{"chat_id": "-10012345", "message_id":3109,
                    "media_type":"photo", "card_kind":"single", "pick_keys":["p"],
                    "text":"Team A – Team B\n" + PENDING + "\n@prophunter",
                    "image_pick":dict(META, source_sport="NHL", sport="NHL",
                                      _verified_nfl_nhl_master_photo_v1=True)}],
          "picks":[dict(META, dedup_key="p", result="win", actual_value=0,
                        settlement_source="example", settled_at="2026-12-13", profit=.44)]}]


def test_one_photo_to_exact_original_with_unchanged_caption():
    renderer = Mock(return_value=PNG)
    ticket = prepare(ENTRY, TARGET, CAPTION_SHA, renderer)
    assert ticket[:3] == (TARGET, CAPTION, PNG)
    assert renderer.call_args.args[0]["actual_value"] == 0
    assert "1✅ 0❌" in renderer.call_args.args[1]
    post = Mock(return_value=SimpleNamespace(status_code=200, json=lambda: {
        "ok":True,"result":{"chat":{"id":-10012345}, "message_id":3109,
                            "caption":CAPTION,"photo":[{"file_id":"new"}]}}))
    assert apply(ticket, ticket[3], "offline", post)
    post.assert_called_once()
    assert post.call_args.args[0].endswith("/editMessageMedia")
    assert post.call_args.kwargs["allow_redirects"] is False
    assert post.call_args.kwargs["files"]["card"][1] == PNG


def test_cannot_guess_caption_or_repair_unverified_legacy_photo():
    renderer = Mock(return_value=PNG)
    with pytest.raises(ValueError, match="live caption"):
        prepare(ENTRY, TARGET, "0"*64, renderer)
    old = deepcopy(ENTRY)
    old[0]["cards"][0]["image_pick"].pop("_verified_nfl_nhl_master_photo_v1")
    with pytest.raises(ValueError, match="provenance"):
        prepare(old, TARGET, CAPTION_SHA, renderer)
    renderer.assert_not_called()


def test_receipt_mismatch_does_not_retry():
    ticket = prepare(ENTRY, TARGET, CAPTION_SHA, lambda *_: PNG)
    post = Mock(return_value=SimpleNamespace(status_code=200, json=lambda: {
        "ok":True,"result":{"chat":{"id":-10099999}, "message_id":3109,
                            "caption":CAPTION,"photo":[{"file_id":"new"}]}}))
    with pytest.raises(ValueError, match="approval"):
        apply(ticket, "wrong", "offline", post)
    post.assert_not_called()
    assert not apply(ticket, ticket[3], "offline", post)
    post.assert_called_once()


def test_handle_only_requires_opt_in_and_preserves_exact_live_caption():
    x=deepcopy(ENTRY)
    original=x[0]["cards"][0]["image_pick"]
    original.update(point=1,direction="under",commence_time="2026-12-12T01:00:00+00:00")
    pick=x[0]["picks"][0]
    pick.update(point=1,direction="under",commence_time="2026-12-12 01:00:00+00:00",
                settled_at="2026-12-12T05:00:00+00:00",settlement_source="prop_hunter_results")
    sha=digest(b"@prophunter")
    renderer=Mock(return_value=PNG)
    with pytest.raises(ValueError,match="live caption"):
        prepare(x,TARGET,sha,renderer)
    renderer.assert_not_called()
    ticket=prepare(x,TARGET,sha,renderer,caption_mode="handle-only")
    assert ticket[1]=="@prophunter"
    expected=digest(("handle-only/"+TARGET+"/"+sha+"/win/"+digest(PNG)).encode())
    assert ticket[3]==expected
    pick["actual_value"]=1
    with pytest.raises(ValueError,match="evidence"):
        prepare(x,TARGET,sha,renderer,caption_mode="handle-only")
    pick["result"]="push"
    push=prepare(x,TARGET,sha,renderer,caption_mode="handle-only")
    assert push[3]!=ticket[3]
    assert "1↔" in renderer.call_args.args[1]
    pick.update(result="dnp",actual_value=None,settlement_note="official nonparticipation")
    with pytest.raises(ValueError,match="evidence"):
        prepare(x,TARGET,sha,renderer,caption_mode="handle-only")
    pick["official_nonparticipation"]=True
    prepare(x,TARGET,sha,renderer,caption_mode="handle-only")
    assert "Nicht eingesetzt" in renderer.call_args.args[1]
