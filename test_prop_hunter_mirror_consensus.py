"""Offline regression for exact native LineFeed mirror quote weighting."""
import unittest
from copy import deepcopy
from prop_hunter_market_consensus import enrich, fair_prob_for


def offer(book, side, odds, *, event="native-event", player="123", type_id=None,
          at="2026-12-31T20:00:00+00:00", source=None):
    raw = {"player_id": player, "type": (1807 if side == "over" else 1806) if type_id is None else type_id}
    return {"sport":"NBA", "league":"NBA", "source_event_id":event,
            "player_name":"Test Player", "home_team":"Team A", "away_team":"Team B",
            "commence_time":at, "market_key":"points", "market":"points",
            "line":20.5, "direction":side, "odds_decimal":odds,
            "bookmaker":book, "source":source or book+"_linefeed", "raw":raw}


def pair(book, over=1.6, under=2.4, **kwargs):
    return [offer(book,"over",over,**kwargs),offer(book,"under",under,**kwargs)]


def consensus(rows):
    return enrich(rows)[0]["raw"]["consensus"]


class MirrorConsensus(unittest.TestCase):
    def test_exact_native_mirrored_pair_votes_once(self):
        independent = pair("independent",2.0,2.0,source="official_example")
        reference = pair("22bet") + independent
        rows = pair("22bet")+pair("megapari")+pair("betandyou")+independent
        before=deepcopy(rows)
        output=enrich(rows)
        c=output[0]["raw"]["consensus"]
        self.assertEqual(c["fair_over"],consensus(reference)["fair_over"])
        self.assertEqual(c["paired_book_count"],2)
        self.assertEqual(c["observed_paired_book_count"],4)
        self.assertEqual(c["mirror_duplicate_pair_votes"],2)
        self.assertEqual(c["mirror_duplicate_side_votes"],4)
        self.assertEqual(c["book_count"],2)
        self.assertEqual(c["source_count"],2)
        self.assertEqual(c["observed_book_count"],4)
        self.assertEqual(c["observed_source_count"],4)
        self.assertEqual(len(output),len(rows))
        self.assertEqual(rows,before)
        self.assertEqual(set(c["books"]),{"22bet","megapari","betandyou","independent"})
        self.assertEqual(set(c["sources"]),{"22bet_linefeed","megapari_linefeed","betandyou_linefeed","official_example"})
        for old,new in zip(rows,output):
            self.assertEqual({k:v for k,v in new.items() if k!="raw"},{k:v for k,v in old.items() if k!="raw"})
            self.assertEqual({k:v for k,v in new["raw"].items() if k!="consensus"},old["raw"])
            self.assertIsNotNone(fair_prob_for(new))

    def test_direct_1xbet_has_separate_provenance(self):
        rows=pair("22bet")+pair("1xbet")
        c=consensus(rows)
        self.assertEqual(c["paired_book_count"],1)
        self.assertEqual(set(c["books"]),{"22bet","1xbet"})
        self.assertEqual(set(c["sources"]),{"22bet_linefeed","1xbet_linefeed"})

    def test_native_mismatch_or_missing_identity_never_collapses(self):
        for other in (pair("megapari",event="different"),pair("megapari",player="other"),
                      pair("megapari",player=None),pair("megapari",at="2026-12-31T20:20:00+00:00"),
                      pair("megapari",source="independent_aggregator"),pair("megapari",type_id=999),
                      pair("megapari",over=1.8)):
            with self.subTest(other=other):
                c=consensus(pair("22bet")+other)
                self.assertEqual(c["paired_book_count"],2)
                self.assertEqual(c["book_count"],2)
                self.assertEqual(c["mirror_duplicate_pair_votes"],0)

    def test_identical_prices_from_unrelated_books_remain_independent(self):
        c=consensus(pair("book_a",source="feed_a")+pair("book_b",source="feed_b"))
        self.assertEqual(c["paired_book_count"],2)
        self.assertEqual(c["mirror_duplicate_side_votes"],0)
        self.assertEqual(c["quote_count"],4)

    def test_cross_book_median_does_not_repeat_mirrored_single_side(self):
        over=offer("22bet","over",1.6)
        reference=[over,offer("other","over",2.0,source="feed"),offer("underbook","under",2.0,source="other_feed")]
        rows=reference+[offer("megapari","over",1.6),offer("betandyou","over",1.6)]
        c=consensus(rows)
        self.assertEqual(c["fair_method"],"cross_book_median")
        self.assertEqual(c["fair_over"],consensus(reference)["fair_over"])
        self.assertEqual(c["mirror_duplicate_side_votes"],2)
        self.assertEqual(c["paired_book_count"],0)

    def test_ambiguous_best_native_identity_blocks_pair_collapse(self):
        rows=pair("22bet")+pair("megapari")+[offer("megapari","over",1.6,player="conflict")]
        c=consensus(rows)
        self.assertEqual(c["paired_book_count"],2)
        self.assertEqual(c["mirror_duplicate_pair_votes"],0)

    def test_provider_paired_fair_prob_does_not_repeat_mirror_receipt(self):
        a=offer("22bet","over",1.6);a["raw"]["paired_fair_prob"]=.6
        b=offer("megapari","over",1.6);b["raw"]["paired_fair_prob"]=.6
        c=offer("other","over",2.,source="independent");c["raw"]["paired_fair_prob"]=.5
        base=consensus([a,c]);result=consensus([a,b,c])
        self.assertEqual(result["fair_method"],"provider_paired")
        self.assertEqual(result["fair_over"],base["fair_over"])

    def test_large_native_mirror_replay_retains_all_receipts(self):
        import random
        rng=random.Random(42)
        rows=[]
        expected={}
        for i in range(500):
            event="native-"+str(i)
            # Unique exact player/fixture group (different player labels), and
            # two independent books whose prices must still be represented.
            candidates=pair("22bet",1.6,2.4,event=event)+pair("megapari",1.6,2.4,event=event)+pair("betandyou",1.6,2.4,event=event)+pair("independent",2.0,2.0,event=event,source="official_example")
            for r in candidates:r["player_name"]="Test "+str(i)
            rows.extend(candidates)
            expected[event]=.55
        rng.shuffle(rows)
        output=enrich(rows)
        self.assertEqual(len(output),4000)
        for r in output:
            c=r["raw"]["consensus"]
            self.assertEqual(c["fair_over"],expected[r["source_event_id"]])
            self.assertEqual(c["paired_book_count"],2)
            self.assertEqual(c["observed_paired_book_count"],4)
            self.assertEqual(c["mirror_duplicate_pair_votes"],2)


if __name__=="__main__":
    unittest.main()
