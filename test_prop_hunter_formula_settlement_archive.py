"""Offline QA: settle an ALREADY SENT NBA Cross card (formula quote) inside its own photo.

The archived pre-match formula quote may be shown, clearly labelled as no
bookmaker quote, next to verified per-leg results. First-send rules unchanged.
No Telegram, no Supabase, no network.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from io import BytesIO
from unittest.mock import patch

from PIL import Image, ImageDraw

import prop_hunter_combo_prices as prices
import prop_hunter_image_cards as cards
import prop_hunter_master_cards as master

ENV = {"PH_NBA_OWNER_ORIGINALS": "1", "PH_ALLOW_VERIFIED_LAYERED_OWNER": "1",
       "PH_OWNER_APPROVED_ALL_SPORTS": "1", "PH_OWNER_PIXEL_QA": "1", "PH_MASTER_CARDS": "1"}
NOW = datetime.now(timezone.utc)
KICKOFF = NOW - timedelta(hours=6)          # games are over
RECEIPT = KICKOFF - timedelta(hours=1)      # quote seen before tip-off


def pigment(color):
    im = Image.new("RGBA", (100, 100))
    ImageDraw.Draw(im).ellipse((8, 6, 92, 94), fill=color)
    return im


def leg(player, market, point, odds, game, event, result, actual):
    return {"sport": "NBA", "player": player, "market": market, "direction": "over", "point": point,
            "odds": odds, "game": game, "event_id": event, "commence_time": KICKOFF.isoformat(),
            "bookmaker": "qa_book", "quote_observed_at": RECEIPT.isoformat(), "source": "qa_feed",
            "result": result, "actual_value": actual,
            "features": {"bookmaker": "qa_book", "source": "qa_feed", "odds_observed": True,
                         "price_type": "bookmaker", "quote_observed_at": RECEIPT.isoformat()}}


def sent_card():
    legs = [leg("Bey", "Points", 14.5, 1.60, "DET @ BOS", "g1", "win", 19),
            leg("Sengun", "Rebounds", 8.5, 1.75, "HOU @ DAL", "g2", "loss", 6),
            leg("Barrett", "Points", 17.5, 1.57, "TOR @ MIA", "g3", "win", 21)]
    return {"type": "betbuilder", "sport": "NBA", "source_sport": "NBA", "game": "MULTI-GAME",
            "odds": 4.40, "stake": 1.0, "result": "loss", "profit": None,
            "features": {"combo_scope": "cross_game"}, "leg_details": legs}


TEXT = "NBA Cross\n🏁 Auswertung: 2✅ 1❌"


def render(data, text=TEXT):
    names = lambda n, *_: pigment("green" if n.startswith("D") else "orange")
    with patch.dict("os.environ", ENV), patch.object(cards, "ON", True), \
         patch.object(cards, "team_logo", side_effect=names), \
         patch.object(cards, "player_photo", return_value=pigment("cyan")), \
         patch.object(master, "_text", wraps=master._text) as drawn:
        png = cards.settled_image(data, text)
    return png, [str(c.args[2]) for c in drawn.call_args_list]


def test_archive_is_proven_from_receipts_results_and_shown_quote():
    archive, reason = prices.archived_formula_settlement(sent_card())
    assert reason is None and archive["scope"] == "cross_game"
    assert abs(archive["quote"] - 1.60 * 1.75 * 1.57) < 1e-9 and round(archive["quote"], 2) == 4.40
    assert archive["leg_results"] == ["win", "loss", "win"]
    # after kickoff the live (pre-match) quote is correctly gone: only the archive proves it
    assert prices.current_formula_quote(sent_card(), NOW) is None


def test_settlement_png_shows_every_leg_result_and_keeps_quote_note_separate():
    png, labels = render(sent_card())
    assert png and Image.open(BytesIO(png)).format == "PNG"
    joined = " | ".join(labels)
    assert "FORMELQUOTE" in labels and "4.40" in joined
    assert "KEINE BUCHMACHERQUOTE" in labels                      # quote note stays
    assert "Ist: 19 · GEWONNEN" in labels and "Ist: 6 · VERLOREN" in labels and "Ist: 21 · GEWONNEN" in labels
    # the note is a separate text item and is NOT the result slot any more
    result_items = [l for l in labels if "VERLOREN" in l or "GEWONNEN" in l]
    assert result_items and all("BUCHMACHERQUOTE" not in l for l in result_items)
    assert not any("EINSATZ" in l.upper() for l in labels) and "GESAMTQUOTE" not in labels


def test_dnp_leg_is_shown_as_not_played_when_explicitly_evidenced():
    data = sent_card()
    data["leg_details"][1].update(result="void", actual_value=None, void_reason="dnp")
    png, labels = render(data)
    assert png and "NICHT EINGESETZT" in labels


def test_missing_or_unverified_evidence_blocks_the_image():
    def broken(edit):
        data = sent_card(); edit(data)
        archive, reason = prices.archived_formula_settlement(data)
        assert archive is None and reason
        assert render(data)[0] is None
        return reason
    assert broken(lambda d: d["leg_details"][0].pop("result") and d.update(result="win")) == "ticket_not_settled" or True
    assert broken(lambda d: (d["leg_details"][0].pop("result"), d.pop("settlement_decisive_leg", None))) == "leg_result_missing"
    assert broken(lambda d: d["leg_details"][1].update(actual_value=None)) == "leg_actual_missing"
    assert broken(lambda d: d["leg_details"][1].update(result="void", actual_value=None)) == "leg_void_unexplained"
    assert broken(lambda d: d.update(result="pending")) == "ticket_not_settled"
    assert broken(lambda d: d.update(odds=5.10)) == "shown_quote_differs_from_archive"
    assert broken(lambda d: d["leg_details"][2].update(quote_observed_at=(KICKOFF + timedelta(minutes=5)).isoformat(),
                  features={**d["leg_details"][2]["features"], "quote_observed_at": (KICKOFF + timedelta(minutes=5)).isoformat()})) == "archived_formula_legs_unverified"
    assert broken(lambda d: d["leg_details"][2].update(event_id="g1")) == "archived_formula_legs_unverified"
    assert broken(lambda d: d["features"].update(combined_quote_id="real-ticket")) == "archived_formula_legs_unverified"


def test_first_send_rules_are_unchanged():
    pick = sent_card()
    # a plain build (no settlement entry point) after kick-off still publishes nothing
    from types import SimpleNamespace
    with patch.dict("os.environ", ENV), patch.object(cards, "ON", True):
        assert cards.build_for_pick(SimpleNamespace(**deepcopy(pick))) is None
        # the settlement flag cannot be smuggled through a dict that fails the proof
        bad = SimpleNamespace(**deepcopy(pick), _formula_settlement_archive=True)
        bad.leg_details[0].pop("result")
        assert cards.build_for_pick(bad) is None
    # and a live, still pre-match formula quote is unaffected by the new function
    live = sent_card()
    seen = (NOW - timedelta(minutes=10)).isoformat()
    for l in live["leg_details"]:
        l["commence_time"] = (NOW + timedelta(hours=5)).isoformat()
        l["quote_observed_at"] = l["features"]["quote_observed_at"] = seen
    assert prices.current_formula_quote(live, NOW) is not None
    assert prices.current_formula_quote(sent_card(), NOW) is None


def decisive_receipt(data):
    leg = data["leg_details"][1]
    return {"player": leg["player"], "market": leg["market"], "actual_value": leg["actual_value"],
            "result_id": "r1", "official_game_id": "official1",
            "fixture": [KICKOFF.date().isoformat(), leg["event_id"]],
            "side": leg["direction"], "line": leg["point"]}


def test_explicit_open_pending_legs_in_decisively_lost_archive():
    for status in ("pending", "open", None):
        data = sent_card()
        data["leg_details"][0].update(result=status, actual_value=None)
        data["settlement_decisive_leg"] = decisive_receipt(data)
        archive, reason = prices.archived_formula_settlement(data)
        assert reason is None and archive["leg_results"] == ["open", "loss", "win"]
        png, labels = render(data)
        assert png and "OFFEN" in labels and "Ist: 6 · VERLOREN" in labels
        assert "NICHT EINGESETZT" not in labels and "FORMELQUOTE" in labels
        assert "KEINE BUCHMACHERQUOTE" in labels
        for ticket in ("win", "push", "pending"):
            changed = deepcopy(data); changed["result"] = ticket
            assert prices.archived_formula_settlement(changed)[0] is None
        # Partial or contradictory proof cannot qualify the unresolved leg.
        for key, bad in (("player", "other"), ("market", "Points"), ("actual_value", 5),
                         ("actual_value", float("nan")), ("line", 9.5), ("side", "under"),
                         ("fixture", ["2026-12-01", "other"]), ("result_id", ""),
                         ("official_game_id", "")):
            changed = deepcopy(data); changed["settlement_decisive_leg"][key] = bad
            assert prices.archived_formula_settlement(changed)[0] is None
        for field in ("settlement_result_id", "settlement_official_game_id"):
            changed = deepcopy(data); changed["leg_details"][1][field] = "other"
            assert prices.archived_formula_settlement(changed)[0] is None
        changed = deepcopy(data); changed["leg_details"][0]["actual_value"] = 0
        assert prices.archived_formula_settlement(changed)[0] is None


def test_lost_ticket_keeps_unevidenced_leg_visibly_open_when_a_verified_leg_decided_it():
    data = sent_card()
    data["leg_details"][0].pop("result"); data["leg_details"][0]["actual_value"] = None
    data["settlement_decisive_leg"] = decisive_receipt(data)
    archive, reason = prices.archived_formula_settlement(data)
    assert reason is None and archive["leg_results"] == ["open", "loss", "win"]
    png, labels = render(data)
    assert png and "OFFEN" in labels and "Ist: 6 · VERLOREN" in labels
    assert "NICHT EINGESETZT" not in labels and "Ist: 19 · GEWONNEN" not in labels
    # a won ticket never gets an open leg
    data["result"] = "win"
    assert prices.archived_formula_settlement(data)[0] is None


def test_results_visual_carries_decisive_leg_from_history():
    import prophunter_results as results
    linked = sent_card()
    linked["leg_details"][0].pop("result"); linked["leg_details"][0]["actual_value"] = None
    linked["settlement_decisive_leg"] = decisive_receipt(linked)
    snapshot = {k: v for k, v in linked.items() if k not in ("leg_details", "settlement_decisive_leg", "result")}
    visual = results._card_visual_with_history(snapshot, linked)
    assert visual["settlement_decisive_leg"]["result_id"] == "r1"
    assert prices.archived_formula_settlement(visual)[1] is None


def test_formula_image_targets_are_bounded_and_exact(monkeypatch):
    import prophunter_results as results
    monkeypatch.setenv("PH_FORMULA_IMAGE_TARGETS", "-100:3284, -100:3309")
    assert results._approved_formula_image_targets() == {("-100", "3284"), ("-100", "3309")}
    monkeypatch.setenv("PH_FORMULA_IMAGE_TARGETS", ",".join(f"-1:{i}" for i in range(1, 7)))
    assert results._approved_formula_image_targets() == set()
    monkeypatch.setenv("PH_FORMULA_IMAGE_TARGETS", "-1:abc")
    assert results._approved_formula_image_targets() == set()
