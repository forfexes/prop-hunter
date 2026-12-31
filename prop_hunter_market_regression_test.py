#!/usr/bin/env python3
"""Offline regression test for sportsbook threshold/market mapping.

Covers the 25.09.2026 failure mode where FanDuel threshold props arrived with a
placeholder handicap=0 and "to hit a triple" was then matched to generic Hits.
"""
from prop_hunter_quote_guard import canonical_market, probability_sane, sanitize_row

def check(value, message):
    if not value:
        raise AssertionError(message)

def _row(player, market, line, odds):
    return {
        "source": "fanduel_direct",
        "bookmaker": "fanduel",
        "sport": "MLB",
        "league": "MLB",
        "source_event_id": "fixture",
        "player_name": player,
        "market": market.lower().replace(" ", "_"),
        "market_key": market.lower().replace(" ", "_"),
        "direction": "over",
        "line": line,
        "odds_decimal": odds,
        "selection": market,
        "raw": {"market_name": market},
    }

def main():
    cases = [
        (_row("Javier Sanoja", "To Record 4+ Hits", 0, 71.0), "hits", 3.5),
        (_row("Miguel Vargas", "To Hit A Triple", 0, 36.0), "triples", 0.5),
        (_row("Otto Lopez", "To Hit A Double", 0, 4.2), "doubles", 0.5),
        (_row("Jo Adell", "To Hit A Single", 0, 2.05), "singles", 0.5),
        (_row("Mike Trout", "To Hit 2+ Home Runs", 0, 51.0), "home_runs", 1.5),
    ]
    for raw, expected_market, expected_line in cases:
        fixed = sanitize_row(raw)
        check(fixed is not None, f"row rejected unexpectedly: {raw}")
        check(fixed["market_key"] == expected_market, f"market {fixed['market_key']} != {expected_market}")
        check(abs(float(fixed["line"]) - expected_line) < 1e-9, f"line {fixed['line']} != {expected_line}")

    check(canonical_market("to_hit_a_triple") == "triples", "triple mapped to generic hits")
    check(canonical_market("to_hit_a_double") == "doubles", "double mapped to generic hits")
    check(canonical_market("to_hit_a_single") == "singles", "single mapped to generic hits")
    check(canonical_market("2 touchdown to be scored by the player including overtime") == "2_plus_td", "2+ TD canonical mapping")
    check(canonical_market("to score 3 touchdowns") == "3_plus_td", "3+ TD canonical mapping")
    td2 = sanitize_row({
        "source":"kambi","bookmaker":"betrivers","sport":"NFL","league":"NFL",
        "player_name":"Derrick Henry","market":"2_touchdown_to_be_scored_by_the_player_including_overtime",
        "direction":"over","line":1.5,"odds_decimal":3.25,"selection":"Yes"
    })
    check(td2 is not None and td2["market_key"]=="2_plus_td" and td2["line"]==1.5, "2+ TD row normalization")
    check(sanitize_row({
        "source":"bovada_direct","bookmaker":"bovada","sport":"NFL","league":"NFL",
        "player_name":"Zay Flowers","market":"longest_reception","direction":"under",
        "line":26.5,"odds_decimal":1.91
    }) is None, "longest reception reached card pool")
    check(sanitize_row({
        "source":"kambi","bookmaker":"betrivers","sport":"NFL","league":"NFL",
        "player_name":"Zay Flowers","market":"player_to_score_a_touchdown_first_half",
        "direction":"over","line":0.5,"odds_decimal":4.0,"selection":"Yes"
    }) is None, "period TD reached full-game card pool")
    check(not probability_sane(.91, 71.0), "91% @71 absurd probability accepted")
    future = sanitize_row({
        "source":"draftkings_direct","bookmaker":"draftkings","sport":"NHL",
        "player_name":"ANA Ducks October Standings","market":"points","direction":"under",
        "line":15.5,"odds_decimal":1.83,"home_team":"Anaheim Ducks","away_team":"LA Kings",
        "selection":"Under 15.5","raw":{"market_name":"October Standings Points"}
    })
    check(future is None, "standings/futures row reached card-eligible pool")
    check(not probability_sane(.92, 36.0), "92% @36 absurd probability accepted")
    check(probability_sane(.60, 1.90), "reasonable probability rejected")

    for label in ("1st Period 2+ Shots on Goal", "2nd Period Player 2+ Shots on Goal",
                  "3rd Period Player 3+ Shots on Goal", "First Period Player 1+ Points",
                  "Period 2 Player 1+ Assists", "3P Player 1+ Points"):
        row = _row("Nikita Kucherov", label, 2.5, 9.3)
        row.update(sport="NHL", league="NHL")
        check(sanitize_row(row) is None, f"period price leaked into full-game pool: {label}")
    row = _row("Nikita Kucherov", "3+ Shots on Goal", 0, 1.5882)
    row.update(sport="NHL", league="NHL")
    clean = sanitize_row(row)
    check(clean is not None and clean["line"] == 2.5 and clean["odds_decimal"] == 1.5882,
          "valid full-game shot threshold rejected")

    # Native sportsbook keys and display labels must agree on full-game scorer thresholds.
    for key, label, expected, threshold in (
        ("to_score_a_touchdown", "Yes", "anytime_td", .5),
        ("player_anytime_touchdown", "To Score A Touchdown", "anytime_td", .5),
        ("player_2plus_touchdowns", "2+ Touchdowns", "2_plus_td", 1.5),
        ("player_2plus_touchdowns", "Multiple Touchdowns", "2_plus_td", 1.5),
        ("2_plus_td", "Yes", "2_plus_td", 1.5),
        ("3_plus_td", "Yes", "3_plus_td", 2.5),
        ("3+ Touchdowns", "3 or more touchdowns", "3_plus_td", 2.5),
    ):
        for side in ("yes", "no"):
            row = _row("Test Player", key, None, 4.0)
            row.update(sport="NFL", league="NFL", market_key=key, market_original=label,
                       raw={}, selection=side, direction=side)
            clean = sanitize_row(row)
            check(clean is not None and clean["market_key"] == expected
                  and clean["line"] == threshold and clean["direction"] == ("over" if side=="yes" else "under")
                  and clean["odds_decimal"] == 4.0, f"TD native alias/side failed: {key}/{label}/{side}")

    for sport, key, label in (
        ("NFL", "player_first_touchdown", "First Touchdown Scorer"),
        ("NFL", "player_last_touchdown", "Last Touchdown Scorer"),
        ("NFL", "anytime_td", "Player To Score First Touchdown"),
        ("NFL", "anytime_td", "First Player To Score A Touchdown"),
        ("NFL", "2_plus_td", "To Score 3 Touchdowns"),
        ("NFL", "2_plus_td", "Anytime Touchdown"),
        ("NFL", "anytime_td", "Passing Touchdowns"),
        ("NFL", "2_plus_td", "2+ Touchdowns First Half"),
        ("NFL", "2_plus_td", "2+ Touchdowns First Quarter"),
        ("MLB", "player_first_home_run", "First Home Run"),
        ("MLB", "home_runs", "Player To Hit Last Home Run"),
        ("MLB", "home_runs", "First To Hit A Home Run"),
        ("NBA", "player_double_double", "First Half Double Double"),
        ("NBA", "triple_double", "Triple Double 1st Quarter"),
    ):
        row = _row("Test Player", key, .5, 4.0)
        row.update(sport=sport, league=sport, market_key=key, market_original=label,
                   raw={}, selection="Yes", direction="over")
        check(sanitize_row(row) is None, f"Unsupported or contradictory quote reached full-game pool: {key}/{label}")

    for source, key, label, supplied, expected in (
        ("bet365", "player_2plus_touchdowns", "Multiple Touchdowns", .5, 1.5),
        ("fanduel_direct", "2_plus_td", "2+ Touchdowns", .5, None),
        ("fanduel_direct", "anytime_td", "Anytime Touchdown", 4.5, None),
        ("fanduel_direct", "3_plus_td", "3+ Touchdowns", 1.5, None),
    ):
        row = _row("Test Player", key, supplied, 4.0)
        row.update(source=source, sport="NFL", league="NFL", market_key=key,
                   market_original=label, raw={}, selection="Yes", direction="over")
        clean = sanitize_row(row)
        check((clean is None if expected is None else clean is not None and clean["line"] == expected),
              f"Contradictory/native placeholder line guard failed: {source}/{key}/{supplied}")

    # Real binary basketball labels and numbered HR total lines remain distinct.
    for sport, key, label, expected, line in (
        ("NBA", "player_double_double", "Double Double", "double_double", .5),
        ("NBA", "player_triple_double", "Triple Double", "triple_double", .5),
        ("MLB", "batter_home_runs", "2+ Home Runs", "home_runs", 1.5),
        ("NFL", "player_passing_touchdowns", "Passing Touchdowns", "passing_touchdowns", 2.5),
    ):
        row = _row("Test Player", key, line, 4.0)
        row.update(sport=sport, league=sport, market_key=key, market_original=label,
                   raw={}, selection="Over", direction="over")
        clean = sanitize_row(row)
        check(clean is not None and clean["market_key"] == expected and clean["line"] == line,
              f"Valid quote lost: {key}/{label}")

    print("MARKET REGRESSION OK: threshold lines + single/double/triple mapping + probability guard")

if __name__ == "__main__":
    main()
