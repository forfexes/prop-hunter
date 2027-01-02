"""Owner-approved, image-optional NBA production using true bookmaker evidence.

All inputs are local QA fixtures. No Telegram or provider access.
"""
import io
from types import SimpleNamespace
import pytest
from PIL import Image, ImageChops, ImageDraw

from prop_hunter_nba_premium_adapter import PremiumDataMissing, render_nba_pick
import prop_hunter_master_cards as master


def portrait():
    image=Image.new("RGBA",(240,340))
    ImageDraw.Draw(image).ellipse((30,20,210,320),fill=(70,120,220,255))
    return image


def crest():
    image=Image.new("RGBA",(90,90))
    ImageDraw.Draw(image).ellipse((8,8,82,82),fill=(30,200,100,255))
    return image


def single():
    return SimpleNamespace(
        source_sport="NBA", type="single", player="QA PLAYER", market="points",
        odds=1.91, stake=1, point=20.5, direction="over",
        commence_time="2027-01-03T17:30:00+00:00",
        game="QA HOME vs QA AWAY", settlement_summary="OFFEN",
        features={"bookmaker":"QA-PROVIDER-NOT-LIVE"})


def rows(photo=None):
    return [{"name":"QA PLAYER","photo":photo,"label":"Over 20.5 points",
             "form":"L5 4/5 · L10 7/10 · L15 11/15"}]


def config(monkeypatch, optional):
    monkeypatch.setenv("PH_MASTER_CARDS","1")
    monkeypatch.setenv("PH_BLOCK_OVERPAINTED_MASTERS","1")
    monkeypatch.setenv("PH_ALLOW_VERIFIED_LAYERED_OWNER","1")
    monkeypatch.setenv("PH_NBA_OWNER_ORIGINALS","1")
    monkeypatch.setenv("PH_MEDIA_OPTIONAL","1" if optional else "0")


def test_missing_photo_and_crests_allow_exact_original_without_placeholders(monkeypatch):
    config(monkeypatch,True)
    letters=[]
    real=master._text
    def labels(*args, **kwargs):
        letters.append(str(args[2]))
        return real(*args,**kwargs)
    monkeypatch.setattr(master,"_text",labels)
    image=render_nba_pick(single(),rows(),[("QA HOME",None),("QA AWAY",None)])
    with Image.open(io.BytesIO(image)) as result:
        assert result.format=="PNG"
        assert result.size[0]==1080 and result.size[1]>=1440
        result.verify()
    assert "QA HOME" in letters and "QA AWAY" in letters
    assert "QA PLAYER" in letters and "Over 20.5 points" in letters
    assert any("@1.91" in entry or "1.91" in entry for entry in letters)


def test_media_omission_is_not_a_bookmaker_or_kickoff_bypass(monkeypatch):
    config(monkeypatch,True)
    s=single()
    scenarios=[
        dict(odds=float("nan")),
        dict(odds=0.99),
        dict(commence_time=None),
        dict(features={}),
        dict(market="invented_unapproved"),
    ]
    for updates in scenarios:
        bad=SimpleNamespace(**{**vars(s),**updates})
        with pytest.raises((ValueError,PremiumDataMissing)):
            render_nba_pick(bad,rows(),[("QA HOME",None),("QA AWAY",None)])


def test_media_omission_needs_explicit_owner_approval(monkeypatch):
    config(monkeypatch,False)
    with pytest.raises(PremiumDataMissing):
        render_nba_pick(single(),rows(),[("QA HOME",None),("QA AWAY",None)])
    with pytest.raises(PremiumDataMissing):
        render_nba_pick(single(),rows(),[("QA HOME",crest()),("QA AWAY",crest())])


def test_existing_valid_media_keeps_original_and_disallows_fake_tiles(monkeypatch):
    config(monkeypatch,True)
    valid=render_nba_pick(single(),rows(portrait()),
                          [("QA HOME",crest()),("QA AWAY",crest())])
    omitted=render_nba_pick(single(),rows(portrait()),
                            [("QA HOME",None),("QA AWAY",None)])
    assert valid != omitted
    with Image.open(io.BytesIO(valid)) as pic:
        assert pic.size[0]==1080
    fake=Image.new("RGBA",(90,90),"white")
    with pytest.raises(ValueError):
        render_nba_pick(single(),rows(portrait()),
                        [("QA HOME",fake),("QA AWAY",crest())])
