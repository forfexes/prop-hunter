from prop_hunter_luma_nba_fallback import propose_missing


def test_luma_secondary_l15():
    apps, luma = [], []
    for i in range(1, 17):
        common = dict(game_id=f"0022600{i:03}", team="DEN", opp="BOS")
        d = f"2026-11-{i:02}"
        apps.append(dict(**common, game_date=d, player_id="203999",
                         league="NBA", final=True, played=True, points=21))
        luma.append(dict(**common, date=d, pid=203999, min=38, pts=50, ast=0,
                         reb=12, usage=31))
    assert propose_missing(apps, luma) == []
    def plan(rows=luma, appearances=apps):
        return propose_missing(appearances, rows, raw_use_authorized=True)
    valid = plan()
    assert len(valid) == 15
    assert valid[-1]["game_date"] == "2026-11-02"
    assert valid[0]["values"] == {"rebounds": 12, "assists": 0}
    assert len(plan(luma[:-1] + [{**luma[-1], "min": 0}])) == 14
    assert len(plan(luma[:-1] + [{**luma[-1], "opp": "LAL"}])) == 14
    assert len(plan(luma + [luma[-1]])) == 14
    assert not plan(appearances=apps + [apps[-1]])
    assert plan(luma[:-1])[-1]["game_date"] == "2026-11-02"
    assert plan([{**row, "game_id": int(row["game_id"])} for row in luma]) == valid
    assert len(plan(luma[:-1] + [{**luma[-1], "game_id": True}])) == 14
    assert len(plan(luma[:-1] + [{**luma[-1], "game_id": 62600347}])) == 14
    assert not plan(appearances=[{**row, "game_id": int(row["game_id"])} for row in apps])
    assert not plan(appearances=[{**app, "league": "WNBA"} for app in apps])


if __name__ == "__main__":
    test_luma_secondary_l15()
    print("LUMA fallback: 14 offline assertions passed")
