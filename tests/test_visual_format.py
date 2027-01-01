#!/usr/bin/env python3
"""2027-01-02 以降の記事の形（3 行まとめ・話者の色・図・答えの節）の検査。"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import learning_watch_article as lw  # noqa: E402
from test_article_check import ARTICLE_CHECK  # noqa: E402
from test_scripts import knowledge  # noqa: E402

SCRIPTS = HERE.parent / "scripts"
SLUG = "20270102-learning-watch"
SUMMARY = """:::message
**🃏 3行でわかる今日の話**

**起きたこと**：研究者が、AI に想起練習の問題を出させ、座学と比べた。
**問い**：想起練習は AI に出題させてよいのか。
**この記事の答え**：**よい。ただし、何を測るかを人が先に決める。**
:::
"""
DIAGRAM = """```mermaid
flowchart TD
    A["🤖 AI が<br/>出題する"] --> B{{"🟡 答えが<br/>合うか"}}
    B -->|"合う"| G["🟢 次へ進む"]
    B -->|"違う"| X["🔴 数日後に<br/>もう一度"]
    X -.-> A

    classDef green fill:#d3f9d8,stroke:#2f9e44,color:#0f4019
    class G green
```
"""


def new_article():
    """旧い形の見本を、新しい形に組み替える。"""
    text = lw.ARTICLE.replace("2026-11-17", "2027-01-02")
    notice = re.search(r"#### AIが書きました🤖\n.*\n", text).group(0)
    intro = re.search(r"^\*\*L\*\*: .*\n", text, flags=re.M).group(0)
    text = text.replace(notice, SUMMARY).replace(intro, "", 1)
    head = "## 思い出す作業を誰が担うか\n"
    text = text.replace(head, "---\n\n🟦 **L** は聞き手の側から、🟧 **A** は技術の側から話します。\n\n" + head + "\n" + intro
                        + "\n📎 **想起練習の研究**（架空の大学）\n\nhttps://example.com/research/adaptive-retrieval-trial\n\n" + DIAGRAM)
    last = "## 小さなチームが再現できる範囲\n"
    text = text.replace(last, last + "\n:::message\n**答え：よい。ただし、何を測るかを人が先に決める。**\n:::\n")
    return text + "\n---\n\n" + notice


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        shutil.copytree(SCRIPTS, self.tmp / "scripts")
        (self.tmp / "articles").mkdir()

    def run_script(self, name, text, slug=SLUG):
        path = self.tmp / "articles" / f"{slug}.md"
        if text is not None:
            path.write_text(text, encoding="utf-8")
        p = subprocess.run([sys.executable, str(self.tmp / "scripts" / name), slug, "--json-only",
                            "--rules", str(knowledge("writing-rules.md"))],
                           capture_output=True, text=True, env={**os.environ, "HOME": str(self.tmp / "home")})
        return json.loads(p.stdout.strip().splitlines()[-1]), path

    def codes(self, text, slug=SLUG):
        return [f.split(":")[0] for f in self.run_script("article-check.py", text, slug)[0]["failures"]]

    def fixed(self):
        out, path = self.run_script("article-fix.py", new_article())
        self.assertGreater(out["speakers"], 10)
        return path.read_text(encoding="utf-8")


class VisualFormat(Base):
    def test_the_old_form_fails_from_the_new_date_on_and_passes_before_it(self):
        old = lw.ARTICLE.replace("2026-11-17", "2027-01-02")
        got = self.codes(old)
        for code in ("FAILURE_SUMMARY_MISSING", "FAILURE_SPEAKER_COLOR", "FAILURE_MERMAID_COUNT", "FAILURE_ANSWER_MISSING"):
            self.assertIn(code, got)
        self.assertEqual(self.codes(lw.ARTICLE, lw.SLUG), [])

    def test_the_new_form_passes_after_the_fix_script_colors_the_speakers(self):
        self.assertEqual(self.codes(new_article()), ["FAILURE_SPEAKER_COLOR"])
        self.assertEqual(self.codes(self.fixed()), [])

    def test_fixing_twice_changes_nothing(self):
        text = self.fixed()
        out, path = self.run_script("article-fix.py", text)
        self.assertEqual(out["speakers"], 0)
        self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_the_fix_script_leaves_an_earlier_article_in_the_old_form(self):
        out, path = self.run_script("article-fix.py", lw.ARTICLE, lw.SLUG)
        self.assertEqual(out["speakers"], 0)
        self.assertIn("\n**L**: ", path.read_text(encoding="utf-8"))

    def test_a_swapped_color_fails(self):
        self.assertIn("FAILURE_SPEAKER_COLOR", self.codes(self.fixed().replace("🟧 **A**：", "🟦 **A**：", 1)))

    def test_an_unlabeled_paragraph_still_fails(self):
        text = self.fixed().replace("## 社内資料に答えさせる前に\n", "## 社内資料に答えさせる前に\n\n誰の発言か分からない段落。\n")
        self.assertIn("FAILURE_SPEAKER_LABELS", self.codes(text))

    def test_a_broken_diagram_fails(self):
        self.assertEqual(self.codes(self.fixed().replace('G["🟢 次へ進む"]', "G[🟢 次へ進む]")), ["FAILURE_MERMAID_SYNTAX"])


class References(Base):
    REF = "📎 **前例：{0}**（架空の百科事典）\n\nhttps://example.org/{0}\n\n"

    def with_refs(self, *names):
        head = "## 検索と学習を分ける\n\n"
        return self.fixed().replace(head, head + "".join(self.REF.format(n) for n in names))

    def result(self, text):
        out = self.run_script("article-check.py", text)[0]
        return [x.split(":")[0] for x in out["failures"]], [w.split(":")[0] for w in out["warnings"]], out["stats"]["references"]

    def test_an_outside_link_needs_the_clip_line_before_it(self):
        failures, warnings, n = self.result(self.with_refs("a", "b"))
        self.assertEqual((failures, n), ([], 2))
        self.assertNotIn("WARNING_REFERENCE_MISSING", warnings)
        bare = self.with_refs("a").replace("📎 **前例：a**（架空の百科事典）\n\n", "")
        self.assertEqual(self.result(bare)[0], ["FAILURE_STRAY_URL"])

    def test_no_reference_is_a_warning_and_four_are_a_failure(self):
        failures, warnings, n = self.result(self.fixed())
        self.assertEqual((failures, n), ([], 0))
        self.assertIn("WARNING_REFERENCE_MISSING", warnings)
        self.assertEqual(self.result(self.with_refs(*"abcd"))[0], ["FAILURE_REFERENCE_COUNT"])

    def test_a_reference_used_in_a_recent_article_is_named(self):
        text = self.with_refs("a")
        (self.tmp / "articles/20270101-tech-watch.md").write_text("https://example.org/a\n", encoding="utf-8")
        self.assertIn("WARNING_REFERENCE_REPEAT", self.result(text)[1])

    def test_an_earlier_article_may_still_link_only_to_its_list(self):
        text = lw.ARTICLE.replace("## 検索と学習を分ける\n\n", "## 検索と学習を分ける\n\n" + self.REF.format("a"))
        self.assertEqual(self.codes(text, lw.SLUG), ["FAILURE_STRAY_URL"])


class MermaidProblems(unittest.TestCase):
    def problems(self, body):
        return ARTICLE_CHECK.mermaid_problems("flowchart TD\n" + body)

    def test_the_example_in_the_style_guide_is_clean(self):
        guide = knowledge("zenn-style.md").read_text(encoding="utf-8")
        blocks = re.findall(r"^ *```mermaid\n(.*?)^ *```", guide, flags=re.S | re.M)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(ARTICLE_CHECK.mermaid_problems(blocks[0]), [])

    def test_each_way_to_lose_the_diagram_is_named(self):
        for body, word in (('A[日本語]', "outside quotes"), ('A["x]', "unbalanced quotes"), ('A["x"', "unbalanced"),
                           ('A["x"] --> end["y"]', "'end'"), ('A["x"]\nclass A red', "without classDef"),
                           ('A["' + "x" * 2000 + '"]', "chars >"), ("\n".join(f"A{i} & B{i} --> C" for i in range(11)), "'&'")):
            self.assertTrue(any(word in p for p in self.problems(body)), (body[:40], self.problems(body)))
        self.assertTrue(ARTICLE_CHECK.mermaid_problems('pie\n"a": 1'))


if __name__ == "__main__":
    unittest.main()
