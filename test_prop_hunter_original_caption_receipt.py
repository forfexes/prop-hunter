"""Offline regression for exact original caption receipt from sendPhoto."""
import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def test_receipt_captures_exact_ack_only():
    tree = ast.parse((ROOT / "prophunter_core_1391.py").read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if not isinstance(body, list):
            continue
        for i, stmt in enumerate(body):
            if ast.unparse(stmt) == "item = dict(payload)":
                for j in range(i + 1, min(i + 12, len(body))):
                    if ast.unparse(body[j]) == "sent.append(item)":
                        block = body[i:j + 1]
                        if "receipt_chat" in ast.unparse(ast.Module(body=block, type_ignores=[])):
                            found.append(block)
                        break
    assert len(found) == 1
    block = compile(ast.Module(body=found[0], type_ignores=[]), "<receipt>", "exec")
    cases = (
        ([{}], "-3", "@prophunter", True, "photo", "@prophunter"),
        ([], "-3", "@prophunter", True, "photo", None),
        ([{}], "-4", "@prophunter", True, "photo", None),
        ([{}], "-3", "keep this text", True, "photo", None),
        ([{}], "-3", "@prophunter", False, "photo", None),
        ([{}], "-3", "@prophunter", True, "text", None),
    )
    for photo, chat, caption, png, media_type, expected in cases:
        ctx = dict(payload=dict(media_type=media_type, original_caption="unverified"), mid=3,
                   data=dict(result=dict(photo=photo, chat=dict(id=chat), caption=caption)),
                   sent=[], png=png, TG_CHAT="-3")
        exec(block, ctx)
        assert ctx["sent"][0].get("original_caption") == expected


if __name__ == "__main__":
    test_receipt_captures_exact_ack_only()
    print("Original caption receipt cases passed")
