"""Offline regression tests; no credentials, network, or production data."""
import unittest
from copy import deepcopy
from prop_hunter_original_card_audit import summarize_original_cards

def item():
    t = {"dedup_key": "pick", "result":"win", "settled_at":"2027-01-01T03:00:00Z"}
    c = {"chat_id":"-12","message_id":23,"card_kind":"single","media_type":"photo","pick_keys":["pick"],
         "settlement_updated_at":"2027-01-01T04:00:00Z","settlement_text":"won",
         "settlement_transport_receipt_v1":{"chat_id":"-12","message_id":"23","method":"image","upload_sha256":"a"*64}}
    return [{"picks":[t],"cards":[c]}]

class AuditTests(unittest.TestCase):
    def state(self,h):
        r=summarize_original_cards(h)
        self.assertEqual(r["card_records"],1)
        self.assertEqual(sum(r["counts"].values()),1)
        return next(iter(r["counts"]))
    def test_post_result_ack_method_and_kind(self):
        h=item()
        before=deepcopy(h)
        self.assertEqual(self.state(h),"terminal_history_with_post_result_transport_ack")
        r=summarize_original_cards(h)
        self.assertEqual(r["post_result_transport_methods"],{"image":1})
        self.assertEqual(r["by_card_kind"]["single"],r["counts"])
        self.assertEqual(h,before)
    def test_legacy_markers_are_not_an_ack(self):
        h=item()
        del h[0]["cards"][0]["settlement_transport_receipt_v1"]
        self.assertEqual(self.state(h),"terminal_history_without_exact_transport_ack")
    def test_wrong_target_or_missing_image_hash_fails(self):
        for patch in ({"message_id":"24"},{"chat_id":"-99"},{"upload_sha256":""},{"method":"text"}):
            h=item()
            h[0]["cards"][0]["settlement_transport_receipt_v1"].update(patch)
            self.assertEqual(self.state(h),"terminal_history_without_exact_transport_ack")
    def test_old_or_unknown_receipt_time(self):
        h=item()
        h[0]["cards"][0]["settlement_updated_at"]="2027-01-01T02:00:00Z"
        self.assertEqual(self.state(h),"terminal_history_ack_older_than_result")
        h[0]["picks"][0].pop("settled_at")
        self.assertEqual(self.state(h),"terminal_history_ack_age_unknown")
    def test_pending_and_invalidated_never_count_as_closed(self):
        h=item()
        h[0]["picks"][0]["result"]="pending"
        self.assertEqual(self.state(h),"history_pending_card")
        h[0]["picks"][0]["quote_invalidated"]=True
        self.assertEqual(self.state(h),"invalidated_ticket_review")
    def test_conflicting_result_and_status_are_not_terminal(self):
        h=item()
        h[0]["picks"][0]["status"]="loss"
        self.assertEqual(self.state(h),"unknown_ticket_state")
        h[0]["picks"][0]["status"]="won"
        self.assertEqual(self.state(h),"terminal_history_with_post_result_transport_ack")
    def test_duplicate_message_and_ticket_fail_closed(self):
        h=item()
        h.append(deepcopy(h[0]))
        self.assertEqual(summarize_original_cards(h)["counts"],{"unsafe_or_unavailable_original":2})
        h=item()
        h[0]["picks"].append(deepcopy(h[0]["picks"][0]))
        self.assertEqual(self.state(h),"unbound_or_ambiguous_ticket")
    def test_caption_separate_and_multi_ticket_requires_all_terminal(self):
        h=item()
        c=h[0]["cards"][0]
        c["settlement_transport_receipt_v1"]={"chat_id":"-12","message_id":"23","method":"caption"}
        self.assertEqual(summarize_original_cards(h)["post_result_transport_methods"],{"caption":1})
        c["combo_ids"]=["combo"]
        h[0]["kombis"]=[{"combo_id":"combo","result":"pending"}]
        self.assertEqual(self.state(h),"history_pending_card")
    def test_malformed_refs_and_gone(self):
        h=item()
        h[0]["cards"][0]["pick_keys"]="pick"
        self.assertEqual(self.state(h),"unbound_or_ambiguous_ticket")
        h[0]["cards"][0]["tg_gone"]=True
        self.assertEqual(self.state(h),"unsafe_or_unavailable_original")

if __name__=="__main__":
    unittest.main()
