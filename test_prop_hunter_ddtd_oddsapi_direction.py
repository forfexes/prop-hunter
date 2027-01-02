"""Offline regression for explicit binary Yes/No in the current Odds API parser."""
import copy
from datetime import datetime, timedelta, timezone
from unittest import TestCase, main
import prophunter_core_1392 as c

NOW=datetime.now(timezone.utc)
UPD=(NOW-timedelta(minutes=20)).isoformat()
OLDER=(NOW-timedelta(minutes=50)).isoformat()
KICK=(NOW+timedelta(hours=5)).isoformat()
DD="player_double_double"
TD="player_triple_double"
def payload(mkey,outcomes,book="bk",stamp=UPD):
    return {"id":"e1","bookmakers":[{"key":book,"markets":[{"key":mkey,"last_update":stamp,"outcomes":outcomes}]}]}
def offer(side,player="A Player",price=3.0,point=None,reverse=False):
    row={"name":player if reverse else side,"description":side if reverse else player,"price":price}
    if point is not None: row["point"]=point
    return row
def parse(data,market=DD,label="Double Double",sport="NBA",kick=KICK):
    return c.extract_props_from_data(data,market,label,None,1.5,sport,"x","Home","Away",kick)
def l15(p,rate=.45,n=15):
    p.features.update(gamelog_n=n,gamelog_l15_n=n,gamelog_dd_rate=rate)
    return p
class ExplicitBinary(TestCase):
    def test_yes_direction_for_both_markets(self):
        for m,label in ((DD,"Double Double"),(TD,"Triple Double")):
            with self.subTest(m=m):
                (p,)=parse(payload(m,[offer("Yes"),offer("No",price=1.4)]),m,label)
                self.assertEqual(p.direction,"yes")
                self.assertEqual(p.odds,3.0)
                self.assertEqual(p.features["source"],"the_odds_api")
                metrics,why=c._basket_binary_yes_metrics(l15(p),c._basket_binary_special(p))
                self.assertIsNone(why);self.assertIsNotNone(metrics)
    def test_over_blank_under_no_unqualified(self):
        for side in ("Over","","Under","No","YES"):
            with self.subTest(side=side):
                self.assertEqual(parse(payload(DD,[offer(side)])),[])
    def test_reverse_repr(self):
        (p,)=parse(payload(DD,[offer("Yes",reverse=True)]))
        self.assertEqual(p.direction,"yes")
    def test_best_explicit_yes_with_exact_book_and_clock(self):
        d=payload(DD,[offer("Yes",price=2.6),offer("Over",price=9),offer("",price=20)],"b1",OLDER)
        d["bookmakers"]+=payload(DD,[offer("Yes",price=3.1),offer("No",price=12)],"b2",UPD)["bookmakers"]
        (p,)=parse(d)
        self.assertEqual((p.odds,p.features["bookmaker"],p.features["market_observed_at"],p.direction),(3.1,"b2",UPD,"yes"))
        self.assertNotIn("quote_observed_at",p.features)
    def test_sharp_yes_no_only_for_fair_prob(self):
        d=payload(DD,[offer("Yes",price=3.0),offer("No",price=1.5),offer("Over",price=12),offer("Under",price=1.01)],c.SHARP_BOOK)
        (p,)=parse(d)
        self.assertEqual(p.pinnacle_odds,3.0);self.assertEqual(p.pinnacle_opp_odds,1.5)
        self.assertAlmostEqual(p.features["fair_prob"],c.no_vig(3.0,1.5))
    def test_unverified_thin_and_probability_gate(self):
        (p,)=parse(payload(DD,[offer("Yes")]))
        s=c._basket_binary_special(p)
        self.assertEqual(c._basket_binary_yes_metrics(copy.deepcopy(p),s)[1],"ddtd_l15_sample")
        self.assertEqual(c._basket_binary_yes_metrics(l15(copy.deepcopy(p),n=9),s)[1],"ddtd_l15_sample")
        self.assertEqual(c._basket_binary_yes_metrics(l15(copy.deepcopy(p),rate=.2),s)[1],"ddtd_prob")
        self.assertEqual(c._basket_binary_yes_metrics(l15(copy.deepcopy(p),rate=.30),s)[1],"ddtd_edge")
        q=l15(copy.deepcopy(p));q.features["odds_observed"]=False
        self.assertEqual(c._basket_binary_yes_metrics(q,s)[1],"unverified_odds")
        for side in ("no","under",""):
            q=l15(copy.deepcopy(p));q.direction=side
            self.assertEqual(c._basket_binary_yes_metrics(q,s)[1],"ddtd_unverified_side")
    def test_rescue_only_measured_l15(self):
        good,thin=parse(payload(DD,[offer("Yes"),offer("Yes","Z Player")]))
        if good.player!="A Player":good,thin=thin,good
        l15(good);l15(thin,n=8)
        for p in good,thin:p.team="Home";p.features["roster_team"]="Home"
        out=c.rescue_picks_from_props([good,thin],max_picks=5)
        self.assertIn("A Player",[x.player for x in out]);self.assertNotIn("Z Player",[x.player for x in out])
        self.assertEqual(next(x for x in out if x.player=="A Player").direction,"yes")
    def test_other_markets_unchanged(self):
        for market,label,sport,o in [("player_anytime_td","Anytime TD","NFL",offer("Yes",price=2.2)),("batter_home_runs","Home Run","MLB",offer("Over",price=4,point=.5)),("player_points_alternate","Points","NBA",offer("Over",price=2,point=24.5))]:
            with self.subTest(market=market):
                (p,)=parse(payload(market,[o]),market,label,sport)
                self.assertFalse(hasattr(p,"direction"))
    def test_expired_cache_does_not_promote_yes(self):
        d=payload(DD,[offer("Yes")],stamp=(NOW-timedelta(hours=13)).isoformat());d["_ph_cache_fallback"]=True
        self.assertEqual(parse(d),[])
    def test_blank_book_rejected(self):
        self.assertEqual(parse(payload(DD,[offer("Yes")],book="")),[])
if __name__=="__main__": main()
