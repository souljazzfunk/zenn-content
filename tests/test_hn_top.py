"""hn-top.py の回帰テスト。ネットワークには出ない。

    python3 -m unittest discover -s openclaw/fleet/zenn-content/tests

標準ライブラリのみ。
"""
import importlib.util
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "hn-top.py"
spec = importlib.util.spec_from_file_location("hn_top", SCRIPT)
hn_top = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hn_top)


def hit(oid, title, points, url="https://example.com/x"):
    return {"objectID": oid, "title": title, "points": points, "url": url,
            "num_comments": 10, "created_at": "2026-12-07T00:00:00Z"}


class IsAiTest(unittest.TestCase):
    def test_ai_titles(self):
        for t in ["OpenAI releases GPT-6", "Claude Fable 5.2", "The state of AI in 2026",
                  "Building agents with MCP", "Gemini 4 is out", "Why LLMs hallucinate"]:
            self.assertTrue(hn_top.is_ai(t), t)

    def test_non_ai_titles(self):
        # "said" の ai、"Mai" の ai、"agile" の ag... は当たらない
        for t in ["He said no to Rust", "Mai Tai recipes", "Show HN: A faster grep",
                  "Rust 2.0 released", "Agile is dead"]:
            self.assertFalse(hn_top.is_ai(t), t)


class PickTest(unittest.TestCase):
    def test_filters_and_sorts_by_points(self):
        rows = hn_top.pick([
            hit("1", "Anthropic announces Claude 6", 900),
            hit("2", "A faster grep", 1200),
            hit("3", "OpenAI board news", 450),
            hit("4", "Small AI tweak", 120),
        ], min_points=300)
        self.assertEqual([r["hn_url"] for r in rows],
                         ["https://news.ycombinator.com/item?id=1", "https://news.ycombinator.com/item?id=3"])

    def test_ask_hn_without_url_uses_hn_link(self):
        rows = hn_top.pick([hit("9", "Ask HN: Is AI coding worth it?", 500, url=None)], min_points=300)
        self.assertEqual(rows[0]["url"], "https://news.ycombinator.com/item?id=9")

    def test_query_url_has_window_and_threshold(self):
        url = hn_top.query_url(now=1_000_000, days=3, min_points=300)
        self.assertIn("created_at_i%3E740800", url)
        self.assertIn("points%3E%3D300", url)


if __name__ == "__main__":
    unittest.main()
