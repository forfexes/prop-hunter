"""Exercise real receipt classifier without network or production dependencies."""
import ast
from pathlib import Path
import unittest

tree=ast.parse(Path(__file__).with_name("prophunter_results.py").read_text())
ns={}
exec(compile(ast.Module([next(n for n in tree.body if isinstance(n,ast.FunctionDef)
                               and n.name=="_typed_transport_receipt")],[]),
             "prophunter_results.py","exec"),ns)
receipt=ns["_typed_transport_receipt"]


class ReceiptTest(unittest.TestCase):
    def test_caption_and_image_are_distinct(self):
        r={"ok":True,"result":{"chat":{"id":-10},"message_id":2,
                                "photo":[{"file_id":"example"}],"caption":"ok"}}
        args={"target":-10,"message_id":2,"expected_text":"ok"}
        self.assertEqual(receipt(r,method="caption",**args),{"method":"caption"})
        self.assertIsNone(receipt(r,method="image",**args))
        self.assertEqual(receipt(r,method="image",payload=b"image",**args)["method"],"image")
        self.assertIsNone(receipt(r,method="caption",**{**args,"target":-11}))
        self.assertIsNone(receipt(r,method="caption",**{**args,"message_id":3}))
        self.assertIsNone(receipt(r,method="caption",**{**args,"expected_text":"bad"}))
        self.assertIsNone(receipt({"ok":True,"result":True},method="caption",**args))

if __name__=="__main__":
    unittest.main()
