"""Disconnected QA for observed-leg Formula Builder and Cross Mix."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
from types import SimpleNamespace as N
from unittest.mock import patch

from PIL import Image, ImageDraw

import prop_hunter_combo_prices as prices
import prop_hunter_image_cards as cards
import prop_hunter_image_publication_gate as gate
import prop_hunter_master_cards as master
from prop_hunter_builder_engine import formula_leg_detail

def pigment(color):
    im=Image.new("RGBA",(100,100))
    ImageDraw.Draw(im).ellipse((8,6,92,94),fill=color)
    return im

def source(name, game, clock, event, *, book="qa_book", observed=True):
    return N(sport="NBA",player=name,market="Points Over 20.5",direction="over",
             point=20.5,odds=1.90,game=game,event_id=event,commence_time=clock,
             features={"bookmaker":book,"source":"qa_feed","odds_observed":observed,
                       "quote_observed_at":(datetime.now(timezone.utc)-timedelta(minutes=15)).isoformat(),
                       "price_type":"bookmaker","gamelog_n":15,
                       "gamelog_l15_n":15,"gamelog_l15_line":20.5,
                       "gamelog_l15_direction":"over"})

def formula(cross=False):
    when=(datetime.now(timezone.utc)+timedelta(hours=24)).isoformat()
    first=source("QA Athlete A","Boston Celtics @ New York Knicks",when,"game1")
    second=source("QA Athlete B","Miami Heat @ Chicago Bulls" if cross else first.game,
                  when,"game2" if cross else "game1")
    return N(type="betbuilder",sport="NBA",team="",game="MULTI-GAME" if cross else first.game,
             commence_time=None if cross else when,odds=3.61,stake=1.0,
             features={"combo_scope":"cross_game" if cross else "same_game"},
             leg_details=[formula_leg_detail(first),formula_leg_detail(second)])

def test_formula_quote_requires_exact_per_leg_price_and_event():
    for cross in (False,True):
        pick=formula(cross)
        accepted,deferred,_=prices.analyse_formula_candidates([pick])
        assert not accepted and deferred==[pick]
        assert prices.calculated_combo_quote(pick)==3.61
        assert not prices.confirmed_ticket(pick)
        assert not prices.publishable_extra(pick)
        assert not prices.formula_card_metadata(pick)["settle_as_bookmaker_ticket"]
        pick.leg_details[1]["features"]["odds_observed"]=False
        assert prices.calculated_combo_quote(pick) is None

def test_formula_rejects_duplicate_incompatible_or_stale_legs():
    for field,value in (
        ("commence_time","2000-01-01T12:00:00Z"),
        ("commence_time","2099-01-01T12:00:00"),
        ("bookmaker","otherbook"),("sport","WNBA"),("event_id","different"),
    ):
        pick=formula()
        pick.leg_details[1][field]=value
        assert prices.current_formula_quote(pick,datetime.now(timezone.utc)) is None
    pick=formula()
    pick.leg_details[1]=dict(pick.leg_details[0])
    assert prices.calculated_combo_quote(pick) is None
    pick=formula()
    pick.features["combined_quote_id"]="stale"
    assert prices.calculated_combo_quote(pick) is None

def test_active_original_publication_renders_non_bookmaker_formula():
    env={"PH_NBA_OWNER_ORIGINALS":"1","PH_ALLOW_VERIFIED_LAYERED_OWNER":"1",
         "PH_OWNER_APPROVED_ALL_SPORTS":"1","PH_OWNER_PIXEL_QA":"1","PH_MASTER_CARDS":"1"}
    for cross in (False,True):
        pick=formula(cross)
        with patch.dict("os.environ",env), patch.object(cards,"ON",True), \
             patch.object(cards,"team_logo",side_effect=lambda name,*_:pigment("green" if name.startswith("Boston") else "orange")), \
             patch.object(cards,"player_photo",return_value=pigment("cyan")), \
             patch.object(master,"_text",wraps=master._text) as drawn:
            accepted,blocked=gate.filter_verified_nba_images([pick],cards)
            assert accepted==[pick] and blocked==0
            im=Image.open(BytesIO(pick._verified_owner_png))
            assert im.format=="PNG"
            labels=[str(c.args[2]) for c in drawn.call_args_list]
            assert "FORMELQUOTE" in labels and "KEINE BUCHMACHERQUOTE" in labels
            assert labels.count("KEINE BUCHMACHERQUOTE") == 1
            assert f"AUSWERTUNG   {master._state('OFFEN')[0]}" in labels
            assert not any(label.startswith("AUSWERTUNG") and "BUCHMACHERQUOTE" in label for label in labels)
            assert ("3.61" if cross else "~ 3.61") in labels
            assert "GESAMTQUOTE" not in labels
            assert not any("EINSATZ" in t.upper() for t in labels)
            if cross:
                assert "PRO TIP — CROSS MIX" in labels

def test_missing_layered_release_does_not_render_text_or_photo():
    with patch.dict("os.environ",{"PH_NBA_OWNER_ORIGINALS":"1","PH_ALLOW_VERIFIED_LAYERED_OWNER":"0"}):
        assert gate.filter_verified_nba_images([formula()],cards)==([],1)

def test_real_builder_and_acca_keep_source_provenance():
    from prop_hunter_builder_engine import _make_builder
    from prop_hunter_acca_engine import _make as make_acca
    for cross in (False,True):
        raw=formula(cross)
        rows=[N(**det) for det in raw.leg_details]
        for row in rows:
            row.probability=0.75
        if cross:
            built=make_acca(rows,"safe",N)
        else:
            with patch("prop_hunter_builder_engine._joint_probability",return_value=(.55,0.4,30)):
                built=_make_builder(rows,"SAFE",N,{})
        assert built is not None and built.sport=="NBA"
        assert prices.calculated_combo_quote(built)==3.61
        assert all(row["features"]["odds_observed"] is True for row in built.leg_details)

def test_formula_requires_real_fresh_quote_timestamp_and_explicit_format():
    now=datetime.now(timezone.utc)
    for captured in (None,now-timedelta(hours=3),now+timedelta(minutes=2)):
        pick=formula()
        pick.leg_details[0]["features"]["quote_observed_at"]=captured
        assert prices.current_formula_quote(pick,now) is None
    for kind in ("big","super","lottery"):
        pick=formula(cross=True)
        pick.type=kind
        assert prices.calculated_combo_quote(pick) is None

def test_exact_price_receipt_from_real_22bet_parser_is_not_database_creation_time():
    from prop_hunter_22bet_points import parse_nba_points_subgame
    from prop_hunter_quote_guard import sanitize_row
    event={"I":99,"O1":"Boston Celtics","O2":"New York Knicks","S":"2099-01-01T19:00:00Z"}
    payload={"Value":{"GE":[{"E":[[{"PL":{"N":"QA Athlete A","I":77},
                      "T":1807,"P":20.5,"C":1.91}]]}]}}
    row=sanitize_row(parse_nba_points_subgame(payload,event)[0])
    observed=prices.captured_22bet_quote(row,direct_payload=True)
    assert observed==row["observed_at"] and observed!=row["commence_time"]
    assert prices.captured_22bet_quote(dict(row,created_at=observed)) is None
    assert prices.captured_22bet_quote(dict(row,snapshot_ts=observed))==observed
    assert prices.captured_22bet_quote(dict(row,snapshot_ts=observed,cache_fallback=True)) is None


def test_settled_cross_image_keeps_formula_and_real_result_apart():
    pick=formula(cross=True)
    pick.result="loss"
    now=datetime.now(timezone.utc)
    for i, leg in enumerate(pick.leg_details):
        leg["result"]="loss" if i==0 else "win"
        leg["actual_value"]=20 if i==0 else 21
        leg["commence_time"]=(now-timedelta(hours=5)).isoformat()
        leg["quote_observed_at"]=(now-timedelta(hours=6)).isoformat()
        leg["features"]["quote_observed_at"]=leg["quote_observed_at"]
    caption="• 2-Leg SAFE · Berechnete Gesamtquote @3.61\n🏁 Auswertung: 0✅ 1❌"
    env={"PH_NBA_OWNER_ORIGINALS":"1","PH_ALLOW_VERIFIED_LAYERED_OWNER":"1",
         "PH_OWNER_APPROVED_ALL_SPORTS":"1","PH_MASTER_CARDS":"1"}
    with patch.dict("os.environ",env), patch.object(cards,"ON",True), \
         patch.object(cards,"team_logo",return_value=pigment("green")), \
         patch.object(cards,"player_photo",return_value=pigment("cyan")), \
         patch.object(master,"_text",wraps=master._text) as drawn:
        assert cards.build_for_pick(pick) is None  # same old snapshot cannot be newly published
        assert cards.settled_image(vars(pick),caption)
        labels=[str(c.args[2]) for c in drawn.call_args_list]
        assert "FORMELQUOTE" in labels and "3.61" in labels
        results=[x for x in labels if x.startswith("AUSWERTUNG")]
        assert len(results)==1 and "VERLOREN" in results[0].upper()
        assert "BUCHMACHERQUOTE" not in results[0]
        assert cards.settled_image(vars(pick),caption.replace("3.61","3.62")) is None
        pick.leg_details[0]["actual_value"]=30
        assert cards.settled_image(vars(pick),caption) is None
        pick.leg_details[0]["actual_value"]=20
        # Even a stale caption cannot override the measured loss.
        drawn.reset_mock()
        assert cards.settled_image(vars(pick),caption.replace("0✅ 1❌","2✅ 0❌"))
        assert any(str(c.args[2]).startswith("AUSWERTUNG") and "VERLOREN" in str(c.args[2]).upper() for c in drawn.call_args_list)
        pick.leg_details[0]["features"]["odds_observed"]=False
        assert cards.settled_image(vars(pick),caption) is None


def test_cross_master_never_relabels_bookie_total_as_formula():
    rows=[{"name":"Player A","label":"Over 8.5","odds":1.6},
          {"name":"Player B","label":"Under 7.5","odds":1.7}]
    with patch.object(master,"_text",wraps=master._text) as drawn:
        assert master.render_list("cross","CROSS MIX","",[],rows,"Quote 9.98","Gewonnen")
    labels=[str(c.args[2]) for c in drawn.call_args_list]
    assert {"FORMELQUOTE","—"}.issubset(labels) and "9.98" not in labels
    assert any(x.startswith("AUSWERTUNG") and "GEWONNEN" in x.upper() for x in labels)

