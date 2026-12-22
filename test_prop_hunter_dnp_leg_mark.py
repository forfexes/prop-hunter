"""Offline: a DNP leg (explicit void_reason) must reach the owner Builder/Lottery
leg slot as the void mark "n–", not as an open "n." mark. Chain under test:
prop_hunter_image_cards._result_text (real card text) -> leg_result_mark.
No Telegram, Supabase or network."""
import prop_hunter_image_cards as cards
from prop_hunter_owner_leg_status import leg_result_mark


def mark(leg, n=3):
    return leg_result_mark(n, cards._result_text(leg))


def test_explicit_dnp_is_void_mark_not_open():
    leg = {"result": "void", "void_reason": "dnp", "actual_value": None}
    assert cards._result_text(leg) == "NICHT EINGESETZT"
    assert mark(leg) == ("3–", "void")
    assert mark({"result": "void", "void_reason": "did_not_play", "actual_value": 0}) == ("3–", "void")


def test_dnp_never_shown_as_measured_zero():
    text = cards._result_text({"result": "void", "void_reason": "dnp", "actual_value": 0})
    assert "Ist" not in text and text == "NICHT EINGESETZT"


def test_void_without_explicit_dnp_is_not_called_dnp():
    # A zero is never inferred to be DNP.
    leg = {"result": "void", "actual_value": 0}
    assert cards._result_text(leg) == "Ist: 0 · VOID"
    assert mark(leg) == ("3–", "void")


def test_pending_and_unknown_stay_open():
    for leg in ({"result": "pending", "actual_value": 12}, {"result": "", "void_reason": "dnp"},
                {"result": "win_pending", "void_reason": "dnp"}, {}):
        assert mark(leg) == ("3.", "open"), leg


def test_other_outcomes_unchanged():
    assert mark({"result": "win", "actual_value": 3.0}) == ("3✓", "won")
    assert mark({"result": "loss", "actual_value": 1}) == ("3✕", "lost")
    assert mark({"result": "push", "actual_value": 5}) == ("3–", "void")


def test_text_lookalikes_do_not_become_void():
    for text in ("nicht eingesetzt?", "NICHT EINGESETZT TEST", "nicht"):
        assert leg_result_mark(1, text) == ("1.", "open"), text
