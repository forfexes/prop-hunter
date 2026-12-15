import io, unittest, tempfile, json
from unittest.mock import patch
from datetime import datetime, timezone
from hashlib import sha256
from prop_hunter_original_replay import prepare, apply

class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,13,tzinfo=timezone.utc)
        card={"chat_id":"-99","message_id":55,"pick_keys":["x"],"media_type":"photo","text":"Original"}
        self.history=json.dumps([{"date":"2026-12-12","cards":[card],"picks":[{"dedup_key":"x","result":"win","commence_time":"2026-12-12T12:00:00Z"}]}]).encode()
        self.db=b'[{"date":"2026-12-12","dedup_key":"x","result":"won"}]'
        self.m={"offset":0,"counts":{"eligible_offline":1},"history_sha256":sha256(self.history).hexdigest(),"db_sha256":sha256(self.db).hexdigest(),
                "targets":[{"chat_id":"-99","message_id":"55","date":"2026-12-12","result":"win","edit_only":True}]}

    def edits(self):
        return prepare(self.m,self.history,self.db,now=self.now)

    def test_dry_builds_original_caption(self):
        method,field,body=self.edits()[0]
        self.assertEqual(method,"editMessageCaption")
        self.assertEqual(body[field],"Original\n\n🏁 Auswertung: Gewonnen")

    def test_only_replace_the_exact_pending_marker(self):
        data=json.loads(self.history)
        data[0]["cards"][0]["text"]="Before\n🏁 Auswertung: ⏳ offen\nAfter"
        self.history=json.dumps(data).encode()
        self.m["history_sha256"]=sha256(self.history).hexdigest()
        self.assertEqual(self.edits()[0][2]["caption"],"Before\n🏁 Auswertung: Gewonnen\nAfter")
        data[0]["cards"][0]["text"]="Before\n🏁 Auswertung: Verloren\nAfter"
        self.history=json.dumps(data).encode()
        self.m["history_sha256"]=sha256(self.history).hexdigest()
        with self.assertRaises(ValueError):
            self.edits()

    def test_changed_snapshot_or_target_and_limit(self):
        with self.assertRaises(ValueError):
            prepare(self.m,self.history,self.db+b" ",now=self.now)
        with self.assertRaises(ValueError):
            prepare(self.m,self.history,self.db,limit=6,now=self.now)
        self.m["targets"][0]["result"]="void"
        with self.assertRaises(ValueError):
            self.edits()

    @patch("prop_hunter_original_replay.os.fsync")
    def test_receipt_requires_exact_target_and_text(self, mocked_sync):
        class Receipt(io.StringIO):
            def fileno(self):
                return 10
        edits=self.edits()
        data=edits[0][2]
        calls=[]
        def opener(req,timeout):
            calls.append(req.get_method())
            return io.StringIO(json.dumps({"ok":True,"result":{"chat":{"id":-99},
                  "message_id":55,"caption":data["caption"]}}))
        with Receipt() as log:
            self.assertEqual(apply(edits,"fake",log,opener),{"confirmed":1})
            log.seek(0)
            self.assertNotIn("Caption",log.read())
        calls.clear()
        def wrong(req,timeout):
            calls.append(1)
            return io.StringIO('{"ok":true,"result":{"chat":{"id":-99},"message_id":56,"caption":"other"}}')
        with Receipt() as log:
            self.assertEqual(apply(edits*2,"fake",log,wrong),{"unconfirmed_stop":1})
        self.assertEqual(len(calls),1)

if __name__=="__main__":
    unittest.main()
