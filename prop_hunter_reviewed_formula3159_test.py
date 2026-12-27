"""Synthetic fixture tests only: no real Supabase row or private original image."""
from copy import deepcopy
import os
import unittest
from unittest.mock import patch

import prop_hunter_reviewed_formula3159 as candidate


def synthetic():
    legs = []
    logs = []
    cases = (
        ("35183909", "Kyshawn George", "WAS Wizards @ BOS Celtics", 14.5, 1.92,
         "2026-12-15T00:40:00+00:00", "2026-12-15T00:30:00+00:00",
         3202630, "401910107", "5174563", ["Washington Wizards", "Wizards", "WSH"],
         ["Boston Celtics", "Celtics", "BOS"], "27", "2", "away", 5),
        ("35183908", "Desmond Bane", "PHI 76ers @ ORL Magic", 20.5, 1.98,
         "2026-12-15T00:10:00+00:00", "2026-12-15T00:00:00+00:00",
         3202629, "401910106", "4066320", ["Philadelphia 76ers", "76ers", "PHI"],
         ["Orlando Magic", "Magic", "ORL"], "20", "19", "home", 18),
    )
    for event, name, game, line, odds, quoted, official, row_id, gid, player_id, away, home, away_id, home_id, role, pts in cases:
        legs.append(dict(player=name, sport="NBA", game=game, event_id=event,
                         market=f"Points Over {line}", point=line, direction="over",
                         commence_time=quoted, odds=odds, bookmaker="draftkings",
                         probability=.65, date="2026-12-14", result="pending",
                         features=dict(source="draftkings_direct", odds_observed=True,
                                       price_type="bookmaker", bookmaker="draftkings",
                                       quote_observed_at="2026-12-14T06:00:00+00:00")))
        logs.append(dict(id=row_id, source="espn_summary", game_id=gid,
                         source_game_id=gid, league="NBA", sport="BASKETBALL",
                         game_date="2026-12-14", player_name=name,
                         normalized_name=name.lower(), team=(away if role=="away" else home)[0],
                         minutes=30, points=pts, raw=dict(
                             athlete=dict(id=player_id, displayName=name),
                             fixture_event_id=gid, fixture_final=True,
                             fixture_athlete_name_unique=True,
                             fixture_home_away=dict(away=away, home=home),
                             fixture_ordered_identity=dict(away=dict(id=away_id), home=dict(id=home_id)),
                             fixture_teams=[away,home], boxscore_team_role=role,
                             boxscore_team_id=away_id if role=="away" else home_id,
                             start_time_utc=official, stat_map=dict(PTS=str(pts), MIN="30"))))
    combo=dict(combo_id="09e515d26ffd4a47",dedup_key="f09f6ad13bd0dc004fb0dc10fb1e10c7e5a4a04f",
               type="betbuilder", sport="NBA", combo_scope="cross_game",
               player="Synthetic pair", date="2026-12-14", stake=0, odds=3.8016,
               result="pending", settlement_invalidated=True, profit=None,
               leg_details=legs, features=dict(price_type="calculated_from_leg_odds",
                   combo_scope="cross_game", formula_indicative_leg_product=3.8016,
                   calculated_combined_odds=3.8016, combined_odds_observed=False))
    image=deepcopy(combo)
    image["_owner_layered_original_v1"]=True
    card=dict(chat_id="-1003861013124",message_id=3159,media_type="photo",
              combo_ids=[combo["combo_id"]],pick_keys=[],image_pick=image,
              text="Synthetic preview\n• 2-Leg SAFE ACCA · Berechnete Gesamtquote @3.80\n@prophunter")
    db=dict(id=2200, dedup_key=combo["dedup_key"], stake=0, odds=3.8016,
            profit=None, result="pending", status="pending")
    return combo,card,db,logs


class ReviewedFormulaTests(unittest.TestCase):
    def setUp(self):
        self.data=synthetic()
        combo,card,db,logs=self.data
        proofs={event:(*candidate._PROOFS[event][:-1], candidate._digest(log))
                for event,log in zip(("35183909","35183908"), logs)}
        self.patches=(
            patch.dict(os.environ, {"PH_FORMULA_IMAGE_TARGETS":"-1003861013124:3159"}),
            patch.multiple(candidate, _PARENT_SHA=candidate._digest(combo),
                           _CARD_SHA=candidate._digest(card), _DB_SHA=candidate._digest(db),
                           _PROOFS=proofs))
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def test_visual_only_uses_real_reporter(self):
        original=deepcopy(self.data)
        result=candidate.prepare(*self.data)
        self.assertIsNotNone(result)
        self.assertEqual(result["visual"]["result"],"loss")
        self.assertIsNone(result["visual"]["profit"])
        self.assertEqual(result["visual"]["odds"],3.8016)
        self.assertEqual(result["visual"]["stake"],0)
        self.assertEqual([(l["result"],l["actual_value"])
                          for l in result["visual"]["leg_details"]],[("loss",5),("loss",18)])
        self.assertNotIn("+0.00u",result["text"])
        self.assertEqual(self.data,original)
        self.assertTrue(all(row["pick_raw"]["_reporter_only"] for row in result["receipts"]))

    def test_absent_or_wrong_target(self):
        for value in ("","-1003861013124:3160","-1003861013124:3159,"*6):
            with self.subTest(value=value),patch.dict(os.environ,{"PH_FORMULA_IMAGE_TARGETS":value}):
                self.assertIsNone(candidate.prepare(*self.data))

    def test_mutations_fail_closed(self):
        for index,key,value in ((0,"stake",1),(0,"quote_invalidated",True),
                (0,"quality_invalidated",True),(0,"result","win"),
                (1,"message_id",3160),(1,"chat_id","-1"),(1,"image_pick",None),
                (1,"tg_gone",True),(2,"id",2201),(2,"profit",0)):
            with self.subTest(index=index,key=key):
                data=deepcopy(self.data)
                data[index][key]=value
                self.assertIsNone(candidate.prepare(*data))
        for key,value in (("fixture_final",False),("fixture_athlete_name_unique",False),
                          ("fixture_event_id","wrong"),("boxscore_team_role","away"),
                          ("start_time_utc","2026-12-15T02:00:00+00:00")):
            with self.subTest(key=key):
                data=deepcopy(self.data)
                data[3][1]["raw"][key]=value
                self.assertIsNone(candidate.prepare(*data))
        combo,card,db,logs=self.data
        self.assertIsNone(candidate.prepare(combo,None,db,logs))
        self.assertIsNone(candidate.prepare(combo,card,db,logs+[logs[0]]))

    def test_render_failure_and_missing_plan(self):
        plan=candidate.prepare(*self.data)
        self.assertIsNotNone(plan)
        never=lambda *args: self.fail("unexpected renderer/pixel check")
        self.assertIsNone(candidate.render_preview(None,never,never))
        self.assertIsNone(candidate.render_preview(plan,lambda *_:None,never))
        self.assertIsNone(candidate.render_preview(plan,lambda *_:b"not PNG",never))
        def broken(*args):
            raise RuntimeError("unavailable")
        self.assertIsNone(candidate.render_preview(plan,broken,never))
        self.assertIsNone(candidate.render_preview(plan,lambda *_:b"\x89PNG\r\n\x1a\n",
                                                    lambda *_:(False,"bad owner pixels")))


if __name__=="__main__":
    unittest.main()
