#!/usr/bin/env python3

import importlib.util
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "article_check", REPO / "scripts" / "article-check.py"
)
ARTICLE_CHECK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ARTICLE_CHECK)
ARTIFACTS = Path(
    "/home/ubuntu/.openclaw/shared/artifacts/checks/20260922-tech-watch"
)


def artifacts_available():
    # GitHub の runner には読めない /home/ubuntu があり、Path.exists() が PermissionError を投げる
    try:
        return ARTIFACTS.exists()
    except OSError:
        return False


HAVE_ARTIFACTS = artifacts_available()


def main_lines(text):
    _, body = ARTICLE_CHECK.parse_frontmatter(text)
    lines = body.splitlines()
    list_idx = next(
        i for i, line in enumerate(lines) if line.startswith("## 今日の")
    )
    list_end = next(
        i for i in range(list_idx + 1, len(lines)) if lines[i].startswith("## ")
    )
    return lines[:list_idx] + lines[list_end:]


class SpeakerLabelTest(unittest.TestCase):
    @unittest.skipUnless(HAVE_ARTIFACTS, "local review artifacts unavailable")
    def test_historical_unlabeled_paragraphs_are_detected(self):
        text = (ARTIFACTS / "run-2.article.md").read_text(encoding="utf-8")
        self.assertEqual(
            4,
            len(ARTICLE_CHECK.unlabeled_dialogue_paragraphs(main_lines(text))),
        )

    @unittest.skipUnless(HAVE_ARTIFACTS, "local review artifacts unavailable")
    def test_corrected_final_version_is_accepted(self):
        text = (ARTIFACTS / "run-3.article.md").read_text(encoding="utf-8")
        self.assertEqual(
            [], ARTICLE_CHECK.unlabeled_dialogue_paragraphs(main_lines(text))
        )

    def test_the_same_speaker_twice_in_a_row_is_reported(self):
        lines = ["🟦 **L**：問い。", "", "🟧 **A**：答え。", "", "🟧 **A**：続き。", "", "🟦 **L**：次。"]
        self.assertEqual([3], ARTICLE_CHECK.repeated_speaker_turns(lines))

    def test_a_block_between_two_turns_of_one_speaker_is_allowed(self):
        for block in (["| a | b |", "|---|---|"], ["```mermaid", "flowchart LR", "```"], ["> 引用"],
                      ["📎 **記事**（発表元）", "", "https://example.com/a"], ["- 項目"], ["## 見出し"]):
            lines = ["🟧 **A**：答え。", "", *block, "", "🟧 **A**：続き。", "", "🟦 **L**：次。"]
            self.assertEqual([], ARTICLE_CHECK.repeated_speaker_turns(lines), block)

    def test_labels_inside_a_code_example_are_not_turns(self):
        lines = ["🟦 **L**：問い。", "```text", "**L**: 例。", "**L**: 例。", "```", "🟧 **A**：答え。"]
        self.assertEqual([], ARTICLE_CHECK.repeated_speaker_turns(lines))

    def test_each_prose_paragraph_requires_its_own_label(self):
        lines = [
            "**L**: 問い。", "", "## テーマ", "", "**A**: 一段目。", "",
            "同じ話者の二段目。", "", "**L**: 次の問い。",
        ]
        self.assertEqual(
            ["同じ話者の二段目。"],
            ARTICLE_CHECK.unlabeled_dialogue_paragraphs(lines),
        )

    def test_structural_blocks_do_not_need_labels(self):
        lines = [
            "**L**: 問い。", "", "## テーマ", "", "**A**: 説明。", "",
            "```text", "code", "```", "", "| 列 |", "| --- |", "| 値 |", "",
            "> 引用", "", "- 箇条書き", "", ":::message", "注記", "", "続き", ":::", "",
            "**L**: 次の問い。",
        ]
        self.assertEqual([], ARTICLE_CHECK.unlabeled_dialogue_paragraphs(lines))


class MarkdownSignalTest(unittest.TestCase):
    def test_raw_escape_outside_code_is_detected(self):
        text = "**A**: 前半。\\n\\n**L**: 後半。\n```text\n\\n\\t\n```\n`\\n`"
        self.assertEqual(["\\n", "\\n"], ARTICLE_CHECK.raw_escape_sequences(text))

    def test_numeric_density_flags_three_values_in_prose(self):
        lines = ["**A**: 成功率は 90%、99%、99.9% と段階的に上がった。"]
        self.assertEqual(1, len(ARTICLE_CHECK.numeric_density_candidates(lines)))

    def test_numeric_density_ignores_structures_dates_urls_and_code(self):
        lines = [
            "**A**: 2026-10-03 に公開した。",
            "| 1 | 2 | 3 |",
            "- 1、2、3",
            "> 1、2、3",
            "```text", "1 2 3", "```",
            "**A**: https://example.com/1/2/3 を参照した。",
        ]
        self.assertEqual([], ARTICLE_CHECK.numeric_density_candidates(lines))

    def test_numeric_density_treats_compound_values_as_single_values(self):
        lines = [
            "**A**: 1万6000人が100万件を処理した。",
            "**L**: 9×9数独を約15秒で解いた。",
            "**A**: 料金は5分の1である。",
            "**A**: Claude Fable 5.1 は62点で、費用を36%減らした。",
            "**A**: SWE-2 はSWE-1.7より127から53へ減らした。",
            "**A**: HTML 5 Canvasへ3枚を描いた。",
        ]
        self.assertEqual([], ARTICLE_CHECK.numeric_density_candidates(lines))


class RepeatedFilmTest(unittest.TestCase):
    """L の映画が直近の記事と同じなら知らせる（台帳 F246）。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def put(self, slug, line):
        (self.dir / f"{slug}.md").write_text(f"---\ntitle: x\n---\n{line}\n", encoding="utf-8")

    def repeated(self, line, slug="20261225-tech-watch"):
        return ARTICLE_CHECK.repeated_films(slug, f"---\ntitle: x\n---\n{line}\n", self.dir)

    def test_a_film_from_a_recent_article_of_another_series_is_reported(self):
        self.put("20261224-learning-watch", "**L**: 『her』みたいだ。")
        self.assertEqual({"her": "20261224-learning-watch"}, self.repeated("**L**: 『her』を思い出す。"))

    def test_only_what_l_says_counts(self):
        self.put("20261224-learning-watch", "**A**: 『her』の話ですね。")
        self.assertEqual({}, self.repeated("**L**: 『her』を思い出す。"))

    def test_later_articles_other_files_and_the_article_itself_are_ignored(self):
        for slug in ("20261225-tech-watch", "20261226-learning-watch", "20261201-some-essay"):
            self.put(slug, "**L**: 『her』みたいだ。")
        self.assertEqual({}, self.repeated("**L**: 『her』を思い出す。"))

    def test_a_film_older_than_the_lookback_may_return(self):
        self.put("20261201-tech-watch", "**L**: 『her』みたいだ。")
        for day in range(2, 2 + ARTICLE_CHECK.FILM_LOOKBACK):
            self.put(f"202612{day:02d}-tech-watch", "**L**: 映画なし。")
        self.assertEqual({}, self.repeated("**L**: 『her』を思い出す。"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
