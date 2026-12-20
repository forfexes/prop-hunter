from types import SimpleNamespace as NS
import prop_hunter_builder_engine as B


def prop(market="Rebounds Over 9.5", point=9.5, hits=11, n=15, line=9.5, direction="over", odds=3.1):
    return NS(market=market, point=point, direction=direction, odds=odds, sport="NBA",
              features={"gamelog_l15_hits": hits, "gamelog_l15_n": n, "gamelog_l15_line": line,
                        "gamelog_l15_direction": "over"})


def test_proven_milestone_over_is_allowed_above_default_cap():
    assert B._milestone_over_proven(prop())
    assert B._milestone_over_proven(prop("Assists Over 6.5", 6.5, 10, 15, 6.5))
    assert B._milestone_over_proven(prop("Three Pointers Made Over 2.5", 2.5, 10, 14, 2.5))


def test_unproven_or_other_markets_keep_default_cap():
    assert not B._milestone_over_proven(prop(hits=8))                 # 53% < 60%
    assert not B._milestone_over_proven(prop(hits=3, n=3))            # tiny sample
    assert not B._milestone_over_proven(prop(line=8.5))               # other line
    assert B._milestone_over_proven(prop("Points Over 20.5", 20.5, 12, 15, 20.5))  # points milestones now covered
    assert not B._milestone_over_proven(prop("Points Over 20.5", 20.5, 8, 15, 20.5))
    assert not B._milestone_over_proven(prop("Total Bases Over 1.5", 1.5, 12, 15, 1.5))
    assert not B._milestone_over_proven(prop(direction="under"))
