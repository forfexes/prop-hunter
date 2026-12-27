"""Review-only exact #3159 formula-card proof. Not imported by production.

No I/O or dispatch. Input projections must come from the retained exact
parent/card and native ESPN records; do not feed arbitrary source records.
"""
from copy import deepcopy
import hashlib
import json
import math

TARGET = ("-1003861013124", "3159")
_PARENT_SHA = "4e23a7841fea5d49e9e7ad9bf12dbfb258be6dd89061bf8d744ae5ebeff4f4a7"
_CARD_SHA = "bc225ead379be478b3eb3f8aff93d75949d542cfcec081a87990db0947f4b844"
_DB_SHA = "a68bd50391c600047ab556d06627ae22b7dc4c48eb75419afb23cd5aefe2e0ee"
_PROOFS = {
    "35183909": ("Kyshawn George", "WAS Wizards @ BOS Celtics",
                 "Washington Wizards @ Boston Celtics", 3202630, "401910107",
                 "5174563", "27", "away", "27", "2", 5, 14.5,
                 "c5be855e1becf69862ee2520bc282d3422de5870c02c13441645e715d1311c00"),
    "35183908": ("Desmond Bane", "PHI 76ers @ ORL Magic",
                 "Philadelphia 76ers @ Orlando Magic", 3202629, "401910106",
                 "4066320", "19", "home", "20", "19", 18, 20.5,
                 "53c23c7bd6b58989ab3547c2b2ddb0b971ee3cc43750002a4148d85e5d868f9e"),
}


def _canonical(value):
    if isinstance(value, dict):
        return {key: _canonical(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_canonical(item) for item in value]
    if type(value) is float and math.isfinite(value) and value.is_integer():
        return int(value)
    return value


def _digest(value):
    return hashlib.sha256(json.dumps(
        _canonical(value), sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()


def prepare(combo, card, db_projection, logs):
    """A pure, isolated, explicit-target result candidate, never a DB settlement."""
    import prophunter_results as reporter
    import prop_hunter_settler as settler
    from prop_hunter_shared_utils import hash_key, pick_id
    from prop_hunter_combo_prices import archived_formula_settlement, confirmed_ticket

    if reporter._approved_formula_image_targets() != {TARGET}:
        return None
    try:
        if (_digest(combo) != _PARENT_SHA or _digest(card) != _CARD_SHA
                or _digest(db_projection) != _DB_SHA or len(logs) != 2
                or confirmed_ticket(combo)
                or combo.get("features", {}).get("combined_odds_observed") is True
                or combo.get("features", {}).get("combined_quote_id")):
            return None
        if (combo["combo_id"] != "09e515d26ffd4a47"
                or combo["dedup_key"] != "f09f6ad13bd0dc004fb0dc10fb1e10c7e5a4a04f"
                or combo["profit"] is not None or combo["result"] != "pending" or combo["settlement_invalidated"] is not True
                or combo.get("quote_invalidated") or combo.get("quality_invalidated")
                or isinstance(combo["stake"], bool) or combo["stake"] != 0 or combo["odds"] != 3.8016
                or db_projection["id"] != 2200 or db_projection["profit"] is not None
                or db_projection["dedup_key"] != combo["dedup_key"] or db_projection["stake"] != 0
                or db_projection["odds"] != combo["odds"] or db_projection["result"] != "pending"
                or db_projection["status"] != "pending"
                or (str(card["chat_id"]), str(card["message_id"])) != TARGET
                or card["media_type"] != "photo" or card.get("tg_gone")
                or card["combo_ids"] != [combo["combo_id"]] or card["pick_keys"]
                or card["image_pick"]["_owner_layered_original_v1"] is not True
                or card["image_pick"]["stake"] != combo["stake"]
                or card["image_pick"]["odds"] != combo["odds"]
                or card["image_pick"]["leg_details"] != combo["leg_details"]
                or len(combo["leg_details"]) != 2):
            return None

        rows = []
        for leg in combo["leg_details"]:
            name, game, full_game, row_id, gid, athlete, team, role, away, home, actual, line, sha = _PROOFS[leg["event_id"]]
            matches = [row for row in logs if row["id"] == row_id]
            if len(matches) != 1:
                return None
            log = matches[0]
            raw = log["raw"]
            if (_digest(log) != sha or log["source"] != "espn_summary"
                    or log["game_id"] != gid or log["source_game_id"] != gid
                    or raw["fixture_event_id"] != gid or raw["athlete"]["id"] != athlete
                    or raw["athlete"]["displayName"] != name or raw["fixture_final"] is not True
                    or raw["fixture_athlete_name_unique"] is not True
                    or raw["boxscore_team_id"] != team or raw["boxscore_team_role"] != role
                    or raw["fixture_ordered_identity"]["away"]["id"] != away
                    or raw["fixture_ordered_identity"]["home"]["id"] != home
                    or leg["player"] != name or leg["game"] != game or leg["point"] != line
                    or leg["market"] != f"Points Over {line}" or leg["direction"] != "over"):
                return None
            pick = {**leg, "_reporter_only": True, "_require_exact_settlement_fixture": True,
                    "sport": "NBA", "league": "NBA", "sent_date": "2026-12-14"}
            # Retain the actual quoted identity. A separate canonical proof view
            # is used only with pinned, ordered native teams and athlete receipt.
            if (not settler._strict_fixture_matchup(pick, raw)
                    or not settler._verified_ordered_crosswalk(
                        dict(pick, game=full_game), log, settler._pick_commence_dt(pick))
                    or not settler._unique_crosswalk_athlete(log, logs)):
                return None
            value = settler.stat_value(log, "points")
            if (value != actual or raw["stat_map"]["PTS"] != str(actual)
                    or settler.result_for_value(value, line, "over") != "loss"):
                return None
            pid = pick_id(pick)
            rows.append(dict(result_id=hash_key("pick", pid), pick_id=pid, player_name=name,
                             league="NBA", sport="NBA", market=leg["market"], stat_key="points",
                             line=line, side="over", actual_value=value, result="loss",
                             game_id=gid, pick_raw=pick, result_raw=log))
        if len({row["result_id"] for row in rows}) != 2:
            return None

        clone = deepcopy(combo)
        clone["calculated_display_quote"] = clone["odds"]
        scoped_rows = reporter._safe_combo_only_rows(rows)
        if not reporter._settle_combo(clone, *reporter._index_results(scoped_rows), context_picks=[]):
            return None
        if (clone["result"] != "loss" or clone["profit"] is not None
                or clone["stake"] != 0 or clone["odds"] != 3.8016
                or [(leg["result"], leg["actual_value"]) for leg in clone["leg_details"]]
                != [("loss", 5), ("loss", 18)]
                or not all(leg.get("settlement_result_id") and leg.get("settlement_official_game_id")
                           for leg in clone["leg_details"])):
            return None
        visual = reporter._card_visual_with_history(card["image_pick"], clone)
        archive, reason = archived_formula_settlement(visual)
        if (reason or archive != {"quote": 3.8016, "scope": "cross_game",
                                 "leg_results": ["loss", "loss"], "ticket": "loss"}
                or visual["profit"] is not None):
            return None
        text = reporter._decorate_card(card, [], [clone])
        if not text:
            return None
        # The generic decorator uses +0.00u on nonfinancial tickets. Keep the
        # temporary render input honest; actual formula renderer supplies RICHTWERT.
        text = text.replace(" · +0.00u", "")
        plan = {"target": TARGET, "visual": visual, "text": text, "receipts": deepcopy(rows)}
        plan["plan_sha256"] = _digest(plan)
        return plan
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError, RecursionError):
        return None


def render_preview(plan, renderer, verify_pixels):
    """No dispatch; caller must provide existing renderer and pixel proof."""
    import prophunter_results as reporter
    from prop_hunter_combo_prices import archived_formula_settlement, confirmed_ticket
    if (not isinstance(plan, dict) or plan.get("target") != TARGET
            or reporter._approved_formula_image_targets() != {TARGET}):
        return None
    try:
        if set(plan) != {"target", "visual", "text", "receipts", "plan_sha256"}:
            return None
        if plan["plan_sha256"] != _digest({k: v for k, v in plan.items() if k != "plan_sha256"}):
            return None
        visual = deepcopy(plan["visual"])
        archive, reason = archived_formula_settlement(visual)
        if (reason or confirmed_ticket(visual)
                or visual.get("features", {}).get("combined_odds_observed") is True
                or visual.get("features", {}).get("combined_quote_id")
                or archive != {"quote": 3.8016, "scope": "cross_game",
                               "leg_results": ["loss", "loss"], "ticket": "loss"}
                or visual["result"] != "loss" or visual["profit"] is not None
                or isinstance(visual["stake"], bool) or visual["stake"] != 0
                or visual["odds"] != 3.8016 or not isinstance(plan["text"], str)
                or not plan["text"] or len(plan["receipts"]) != 2
                or len(visual["leg_details"]) != 2):
            return None
        for leg, receipt in zip(visual["leg_details"], plan["receipts"]):
            name, game, _, _, gid, _, _, _, _, _, actual, line, sha = _PROOFS[leg["event_id"]]
            pick = receipt["pick_raw"]
            if (leg["result"] != "loss" or leg["actual_value"] != actual
                    or leg["player"] != name or leg["game"] != game or leg["point"] != line
                    or leg["direction"] != "over" or receipt["result"] != "loss"
                    or receipt["actual_value"] != actual or receipt["game_id"] != gid
                    or receipt["player_name"] != name or receipt["line"] != line
                    or pick.get("_reporter_only") is not True or pick["event_id"] != leg["event_id"]
                    or leg["settlement_result_id"] != receipt["result_id"]
                    or leg["settlement_official_game_id"] != gid
                    or _digest(receipt["result_raw"]) != sha):
                return None
        if [leg["actual_value"] for leg in visual["leg_details"]] != [5, 18]:
            return None
        data = renderer(visual, plan["text"])
        if not isinstance(data, bytes) or not data.startswith(b"\x89PNG\r\n\x1a\n"):
            return None
        passed, _reason = verify_pixels(visual, data)
        return data if passed is True else None
    except (KeyError, TypeError, ValueError, RuntimeError, OSError, AttributeError, RecursionError, OverflowError):
        return None
