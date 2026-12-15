import contextlib
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
import unittest

from prop_hunter_original_replay_runner import ReceiptSink, build


class RunnerTest(unittest.TestCase):
    def test_bounded_page_and_offset(self):
        day="2026-12-11"
        picks=[{"dedup_key":"key"+str(i),"result":"win",
                "commence_time":day+"T12:00:00Z"} for i in range(6)]
        cards=[{"chat_id":"-99","message_id":i+1,"pick_keys":[p["dedup_key"]],
                "text":"Original","media_type":"photo"} for i,p in enumerate(picks)]
        history=json.dumps([{"date":day,"picks":picks,"cards":cards}]).encode()
        reads=[]

        def read(d,key):
            reads.append((d,key))
            if key=="key3":
                return [{"dedup_key":key,"date":d,"result":"pending"}]
            return [{"dedup_key":key,"date":d,"result":"win"}]

        counts,edits,_,_,positions=build(history,0,read,datetime(2026,12,12,tzinfo=timezone.utc))
        self.assertEqual(len(reads),5)
        self.assertEqual(len(edits),4)
        self.assertEqual(positions,[0,1,2,4])
        self.assertEqual(counts["next_offset"],5)

    def test_receipts_are_redacted_and_track_first_unconfirmed_position(self):
        output=io.StringIO()
        local=io.StringIO()
        digest=sha256(b"preview").hexdigest()
        fingerprint=sha256(b"request").hexdigest()
        sink=ReceiptSink(local,digest,[3,8])
        with contextlib.redirect_stdout(output):
            for status in ("attempt_started","confirmed","attempt_started","unconfirmed_stop"):
                sink.write(json.dumps({"status":status,"fingerprint":fingerprint}))
            with self.assertRaises(ValueError):
                sink.write(json.dumps({"status":"confirmed","fingerprint":fingerprint,"chat_id":"private"}))
        rows=[json.loads(s) for s in output.getvalue().splitlines()]
        self.assertEqual([r["position"] for r in rows],[3,3,8,8])
        self.assertEqual(sink.index,1)
        self.assertTrue(all(set(r)=={"position","receipt_digest","status","fingerprint"} for r in rows))

if __name__=="__main__":
    unittest.main()
