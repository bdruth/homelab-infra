import io
import json
from pathlib import Path
import re
import stat
import tempfile
import unittest
from contextlib import redirect_stderr


TEMPLATE = Path(__file__).resolve().parents[1] / "templates/agentsview-rehydrate.py.j2"
OLD = "019dd270-32f0-71cb-b9f4-aa556ec7938c"
OTHER = "019dd270-32f0-71cb-b9f4-aa556ec7938d"


def record(kind, payload):
    return json.dumps({"type": kind, "payload": payload}).encode() + b"\n"


def load_tool():
    # These values are unused by the local trim and budget checks.
    rendered = re.sub(r"\{\{[^\n]+?\}\}", "fixture", TEMPLATE.read_text())
    tool = {"__name__": "agentsview_rehydrate"}
    exec(compile(rendered, str(TEMPLATE), "exec"), tool)
    return tool


class CodexTrimTest(unittest.TestCase):
    def setUp(self):
        self.tool = load_tool()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.original = self.root / "original.jsonl"
        self.header = record("session_meta", {"id": OLD, "session_id": OLD, "cwd": "/fixture"})

    def test_last_compaction_and_tail_are_byte_preserved(self):
        bootstrap = record("compacted", {"message": "discard this first compaction"})
        copied_context = record("compacted", {"replacement_history": [
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": f"Preserve {OLD}"}]},
        ]})
        tool_result = record("response_item", {"type": "function_call_output", "output": OLD})
        partial = b'{"type":"event_msg","payload":'
        original = self.header + bootstrap + copied_context + tool_result + partial
        self.original.write_bytes(original)
        index = self.root / "session_index.jsonl"
        index.write_text(json.dumps({"id": OLD, "thread_name": "Original title"}) + "\n"
                         + json.dumps({"id": OTHER, "thread_name": f"Different session mentions {OLD}"}) + "\n")

        self.assertTrue(self.tool["has_compaction"](self.original))
        with redirect_stderr(io.StringIO()):
            new_id, copied = self.tool["trim_codex"](self.original, OLD, session_home=self.root)

        self.assertNotEqual(new_id, OLD)
        path = Path(copied)
        header, tail = path.read_bytes().split(b"\n", 1)
        self.assertEqual(json.loads(header)["payload"]["id"], new_id)
        self.assertEqual(json.loads(header)["payload"]["session_id"], new_id)
        self.assertEqual(tail, copied_context + tool_result)
        self.assertEqual(self.original.read_bytes(), original)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(json.loads(index.read_text().splitlines()[-1])["thread_name"], "Original title (trimmed)")

    def test_missing_or_mismatched_compaction_leaves_no_copy(self):
        self.original.write_bytes(self.header + record("response_item", {"type": "compacted"}))
        self.assertFalse(self.tool["has_compaction"](self.original))
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.tool["trim_codex"](self.original, OLD, session_home=self.root)
        self.original.write_bytes(self.header + record("compacted", {"message": "latest"}))
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.tool["trim_codex"](self.original, OTHER, session_home=self.root)
        self.assertFalse((self.root / "sessions").exists())

    def test_import_estimate_reads_json_with_whitespace(self):
        self.tool["T3_HISTORY_BUDGET"] = 500
        self.original.write_bytes(record("response_item", {
            "type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "x" * 2000}],
        }))
        self.assertIsNotNone(self.tool["codex_too_big_for_t3"](self.original))


if __name__ == "__main__":
    unittest.main()
