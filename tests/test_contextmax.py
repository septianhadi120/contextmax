"""Stdlib unittest suite for ContextMax (no API calls)."""

import http.client
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import contextmax as cm


class GitignoreTests(unittest.TestCase):
    def test_dir_and_glob_and_negation(self):
        rules = cm.parse_gitignore("build/\n*.log\n!important.log\n/root-only.txt\n")
        self.assertTrue(cm.is_ignored(rules, "build/out.js", False))
        self.assertTrue(cm.is_ignored(rules, "src/debug.log", False))
        self.assertFalse(cm.is_ignored(rules, "important.log", False))
        self.assertTrue(cm.is_ignored(rules, "root-only.txt", False))
        self.assertFalse(cm.is_ignored(rules, "sub/root-only.txt", False))


class CollectTests(unittest.TestCase):
    def test_skips_binary_git_node_modules_and_huge(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "main.py").write_text("print('hi')\n")
            (root / "img.png").write_bytes(b"\x89PNG\x00\x01")
            (root / "blob.dat").write_bytes(b"a\x00b")
            (root / ".git").mkdir()
            (root / ".git" / "config").write_text("[core]\n")
            (root / "node_modules").mkdir()
            (root / "node_modules" / "x.js").write_text("var x;\n")
            (root / "big.txt").write_text("x" * 5000)
            (root / ".gitignore").write_text("ignored.txt\n")
            (root / "ignored.txt").write_text("secret-ish\n")

            col = cm.collect_repo(root, max_file_bytes=1000)
            paths = {f.rel_path for f in col.files}
            self.assertIn("main.py", paths)
            self.assertNotIn("img.png", paths)
            self.assertNotIn("blob.dat", paths)
            self.assertNotIn("big.txt", paths)
            self.assertNotIn("ignored.txt", paths)
            self.assertFalse(any(p.startswith(".git/") for p in paths))
            self.assertFalse(any(p.startswith("node_modules/") for p in paths))


class PromptTests(unittest.TestCase):
    def test_prompt_has_markers_line_numbers_and_criteria(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("x = 1\ny = 2\n")
            col = cm.collect_repo(root)
            prompt = cm.build_user_prompt(col)
            self.assertIn("===== FILE: a.py (2 lines) =====", prompt)
            self.assertIn("1| x = 1", prompt)
            self.assertIn("Long-Context Proof", prompt)
            self.assertIn("Cross-File Attack Chains", prompt)
            self.assertGreater(cm.estimate_tokens(prompt), 10)


class CostTests(unittest.TestCase):
    def test_estimate_cost(self):
        cost = cm.estimate_cost_usd(
            {"prompt_tokens": 1_000_000, "completion_tokens": 1_000_000}
        )
        self.assertAlmostEqual(cost, 0.60)
        self.assertIsNone(cm.estimate_cost_usd({}))


def sse(payload) -> str:
    return "data: " + json.dumps(payload) + "\n"


class SseParsingTests(unittest.TestCase):
    def test_joins_delta_content_and_captures_final_usage(self):
        lines = [
            ": keepalive\n",
            "\n",
            sse({"choices": [{"delta": {"role": "assistant",
                                         "reasoning_content": "thinking"},
                              "finish_reason": None}],
                 "usage": None}),
            "\n",
            sse({"choices": [{"delta": {"content": "Hello "},
                              "finish_reason": None}]}),
            "\n",
            sse({"choices": [{"delta": {"content": "world"},
                              "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                           "total_tokens": 15}}),
            "\n",
            "data: [DONE]\n",
            "\n",
        ]
        result = cm.parse_sse_lines(lines)
        self.assertEqual(result.content, "Hello world")
        self.assertEqual(result.finish_reason, "stop")
        self.assertEqual(result.usage["total_tokens"], 15)
        self.assertEqual(result.reasoning_chars, len("thinking"))
        self.assertEqual(result.chunks, 3)

    def test_bytes_lines_no_usage_and_content_parts(self):
        lines = [
            b'data: {"choices": [{"delta": {"content": '
            b'[{"type": "text", "text": "a"}, {"text": "b"}]}}]}\r\n',
            b"\r\n",
            b"data: [DONE]\r\n",
        ]
        result = cm.parse_sse_lines(lines)
        self.assertEqual(result.content, "ab")
        self.assertEqual(result.usage, {})
        self.assertEqual(result.finish_reason, "unknown")

    def test_multiline_data_and_bare_json_fallback(self):
        result = cm.parse_sse_lines([
            'data: {"choices": [{"delta":\n',
            'data: {"content": "split"}}]}\n',
            "\n",
        ])
        self.assertEqual(result.content, "split")
        bare = cm.parse_sse_lines([
            '{"choices": [{"message": {"content": "plain"},'
            ' "finish_reason": "stop"}], "usage": {"total_tokens": 3}}',
        ])
        self.assertEqual(bare.content, "plain")
        self.assertEqual(bare.usage["total_tokens"], 3)

    def test_error_chunk_and_bad_json_are_clean_errors(self):
        with self.assertRaises(SystemExit) as ctx:
            cm.parse_sse_lines([sse({"error": {"message": "boom"}}), "\n"])
        self.assertIn("boom", str(ctx.exception))
        with self.assertRaises(SystemExit):
            cm.parse_sse_lines(["data: not-json\n", "\n"])


class _FakeResponse:
    def __init__(self, lines):
        self._lines = lines

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter(self._lines)


class CallSavantStreamingTests(unittest.TestCase):
    def _call(self, fake_urlopen, **kwargs):
        with mock.patch.object(cm.urllib.request, "urlopen", fake_urlopen):
            return cm.call_savant(
                api_key="test-key", api_base="https://example.invalid/v1",
                model="subq-savant-1.4", system="s", user="u",
                max_output_tokens=1000, timeout=5, **kwargs,
            )

    def test_streaming_is_default_and_payload_sets_stream_true(self):
        seen = {}

        def fake_urlopen(request, timeout=None):
            seen["payload"] = json.loads(request.data.decode("utf-8"))
            seen["accept"] = request.get_header("Accept")
            return _FakeResponse([
                sse({"choices": [{"delta": {"content": "report"},
                                  "finish_reason": "stop"}],
                     "usage": {"prompt_tokens": 7,
                               "completion_tokens": 3,
                               "total_tokens": 10}}).encode(),
                b"\n",
                b"data: [DONE]\n",
            ])

        content, usage, _elapsed, finish = self._call(fake_urlopen)
        self.assertEqual(content, "report")
        self.assertEqual(usage["total_tokens"], 10)
        self.assertEqual(finish, "stop")
        self.assertTrue(seen["payload"]["stream"])
        self.assertEqual(seen["payload"]["temperature"], 1)
        self.assertEqual(seen["accept"], "text/event-stream")

    def test_remote_disconnected_is_clean_error_with_hint(self):
        def fake_urlopen(request, timeout=None):
            raise http.client.RemoteDisconnected(
                "Remote end closed connection without response")

        with self.assertRaises(SystemExit) as ctx:
            self._call(fake_urlopen, stream=False)
        message = str(ctx.exception)
        self.assertIn("272-275s", message)
        self.assertIn("--no-stream", message)

    def test_mid_stream_drop_reports_partial_chars(self):
        def exploding_lines():
            yield sse({"choices": [{"delta": {"content": "partial"}}],
                       }).encode()
            yield b"\n"
            raise ConnectionResetError("connection reset by peer")

        def fake_urlopen(request, timeout=None):
            return _FakeResponse(exploding_lines())

        with self.assertRaises(SystemExit) as ctx:
            self._call(fake_urlopen)
        message = str(ctx.exception)
        self.assertIn("7 characters", message)
        self.assertIn("Streaming was already on", message)

    def test_timeout_is_clean_error(self):
        def fake_urlopen(request, timeout=None):
            raise TimeoutError("The read operation timed out")

        with self.assertRaises(SystemExit) as ctx:
            self._call(fake_urlopen)
        self.assertIn("--timeout", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
