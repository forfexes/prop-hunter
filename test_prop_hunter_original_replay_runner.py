import contextlib
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
import unittest
from unittest.mock import patch

from prop_hunter_original_replay_runner import ReceiptSink, build, entrypoint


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

    def test_dispatch_exact_preview_and_conflicting_apply_have_no_writes(self):
        day="2026-12-11"
        picks=[{"dedup_key":str(i),"result":"win","commence_time":day+"T12:00:00Z"}
               for i in range(25)]
        cards=[{"chat_id":"-99","message_id":i+1,"pick_keys":[p["dedup_key"]],"text":"Original"}
               for i,p in enumerate(picks)]
        raw=json.dumps([{"date":day,"picks":picks,"cards":cards}]).encode()
        positions="0,2,4,6,8,10,12,14,16,18,20,22,24"
        reads=[]
        def evidence(d,k):
            reads.append(int(k))
            return [{"dedup_key":k,"date":d,"result":"win"}]
        cfg={"GITHUB_REF":"refs/heads/main","GITHUB_SHA":"demo","SUPABASE_URL":"unused",
             "SUPABASE_KEY":"unused","GITHUB_EVENT_NAME":"workflow_dispatch"}
        output=io.StringIO()
        with contextlib.redirect_stdout(output), patch("sys.argv",["runner","--offset","0",
                 "--positions",positions]), patch.dict("os.environ",cfg,clear=True), \
             patch("prop_hunter_original_replay_runner.Path") as file, \
             patch("prop_hunter_original_replay_runner.reader",return_value=evidence), \
             patch("prop_hunter_original_replay_runner.apply") as apply:
            file.return_value.read_bytes.return_value=raw
            self.assertEqual(entrypoint(),0)
            self.assertEqual(reads,list(range(0,25,2)))
            preview=json.loads(output.getvalue().splitlines()[0])
            self.assertEqual(preview["ready"],13)
            with patch.dict("os.environ",{"REPLAY_MODE":"apply","TELEGRAM_BOT_TOKEN":"dummy",
                              "REPLAY_APPROVAL":preview["approval_digest"]}):
                self.assertEqual(entrypoint(),1)
                apply.assert_not_called()
                with patch.dict("os.environ",{"REPLAY_REVIEWED_POSITIONS":positions}):
                    apply.return_value={"confirmed":13}
                    with patch("prop_hunter_original_replay_runner.tempfile.TemporaryFile",return_value=io.StringIO()):
                        self.assertEqual(entrypoint(),0)
                    self.assertEqual(len(apply.call_args.args[0]),13)
                    self.assertEqual(apply.call_args.kwargs["pause_seconds"],1)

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
