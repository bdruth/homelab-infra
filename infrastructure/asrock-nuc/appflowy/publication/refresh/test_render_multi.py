"""Offline v1 snapshot checks. Run with the unprivileged decoder's Python."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

import pycrdt as y

from render import envelope, render, serialize


def example():
    doc = y.Doc()
    blocks = {}
    for key, kind, parent, attrs in [
        ("root", "page", "", {"metadata": "PRIVATE"}),
        ("body", "heading", "root", {"level": 2, "author": "PRIVATE"}),
        ("photo", "image", "root", {"url": "https://example.org/photo", "width": 88}),
        ("empty", "paragraph", "root", {}),
        ("deleted", "paragraph", "root", {}),
    ]:
        block = dict(id=key, ty=kind, parent=parent, children=key, data=json.dumps(attrs))
        if kind in ("heading", "paragraph"):
            block.update(external_type="text", external_id=key)
        blocks[key] = y.Map(block)
    texts = y.Map({"body": y.Text(), "deleted": y.Text("PRIVATE")})
    children = y.Map({"root": y.Array(["body", "photo", "empty"]),
                      "deleted": y.Array(["PRIVATE"])})
    doc.get("data", type=y.Map)["document"] = y.Map({
        "page_id": "root", "blocks": y.Map(blocks),
        "meta": y.Map({"children_map": children, "text_map": texts}),
    })
    texts["body"].insert(0, "Visible", {"bold": True, "comment": "PRIVATE"})
    return doc


class RendererTests(unittest.TestCase):
    def test_minimal_public_identity(self):
        page = envelope("site", "new-page", "view", "Shared document")
        self.assertEqual(page, {
            "kind": "document", "schemaVersion": 1, "namespace": "site",
            "publishName": "new-page",
            "view": {"name": "Shared document", "layout": 0, "viewId": "view",
                     "ancestorViews": [], "childViews": [], "databaseRelations": {},
                     "visibleViewIds": [], "icon": None, "extra": None},
        })
        with self.assertRaises(ValueError):
            envelope("site", "new-page", "view", {"author": "PRIVATE"})

    def test_public_content_only_in_both_representations(self):
        page = render(example().get_update())
        self.assertNotIn("PRIVATE", serialize(page))
        raw = page["raw"]["data"]
        self.assertEqual(raw["page_id"], "root")
        self.assertEqual(set(raw["blocks"]), {"root", "body", "photo", "empty"})
        self.assertEqual(json.loads(raw["meta"]["text_map"]["body"]),
                         [{"insert": "Visible", "attributes": {"bold": True}}])
        heading, photo, empty = page["children"]
        self.assertEqual(heading["data"], {"level": 2})
        self.assertEqual(heading["children"][0]["children"], [{"text": "Visible", "bold": True}])
        self.assertEqual(photo["data"], {"url": "https://example.org/photo", "width": 88})
        self.assertEqual(empty["children"][0]["children"], [{"text": ""}])

    def test_missing_root_relation_fails_closed(self):
        doc = example()
        del doc.get("data", type=y.Map)["document"]["meta"]["children_map"]["root"]
        with self.assertRaises(ValueError):
            render(doc.get_update())

    def test_mismatched_parent_fails_closed(self):
        doc = example()
        doc.get("data", type=y.Map)["document"]["blocks"]["body"]["parent"] = "deleted"
        with self.assertRaises(ValueError):
            render(doc.get_update())

    def test_cli_discovers_root_and_honors_old_pins(self):
        state = example().get_update()
        cli = [sys.executable, "-IB", Path(__file__).with_name("render.py")]
        body = subprocess.check_output(cli, input=state)
        self.assertEqual(body, subprocess.check_output(cli + ["root"], input=state))
        self.assertEqual(json.loads(body), render(state))
        with self.assertRaises(ValueError):
            render(state, "different-root")


if __name__ == "__main__":
    unittest.main()
