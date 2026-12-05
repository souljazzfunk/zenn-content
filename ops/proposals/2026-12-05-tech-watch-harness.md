# Harness 改善提案 — 2026-12-05

承認したメッセージの原文: 「全部やっていいよ」
対象レビュー: `~/.openclaw/workspace/performance/2026-12-05-review.md`

life-automation が正本です。取り込み・Deploy まで VPS の harness には反映されません。記事本文・公開状態は変更しません。案2と案3は同じファイルに触れます。適用順は案1（script、test）→案2（writer）→案3（案2適用後の writer）です。
## 1. 同じ話者が連続して話す記事を機械検査が通した

対象ファイル（VPS）: `/home/ubuntu/zenn-content/scripts/article-check.py`, `/home/ubuntu/zenn-content/tests/test_article_check.py`

- 現状の問題: 12/01 の Learning Watch run 1 で A→A が2箇所あったが check は PASS した。style reviewer の S-05 に回り、読者には相手が応答しない不自然な対話が残る。
- 原因: 話者ラベルと両者の存在は検査するが、隣接 turn の話者を比較しない。
- 対策と効果: 隣接 turn が同じ話者なら FAILURE_SPEAKER_ORDER を出す。コード例中の話者表記は除外し、初稿で対話の交互性を直せるようにする。

~~~~diff
--- a/home/ubuntu/zenn-content/scripts/article-check.py
+++ b/home/ubuntu/zenn-content/scripts/article-check.py
@@ -107,1 +107,17 @@
+def consecutive_speaker_turns(lines):
+    """本文の隣接する同一話者の発話位置（1-based）を返す。コード例は除く。"""
+    prose, in_fence = [], False
+    for line in lines:
+        if line.lstrip().startswith(("```", "~~~")):
+            in_fence = not in_fence
+            prose.append("")
+        elif in_fence:
+            prose.append("")
+        else:
+            prose.append(line)
+    turns = split_turns(prose)
+    return [i + 1 for i in range(1, len(turns))
+            if turns[i]["speaker"] == turns[i - 1]["speaker"]]
+
+
 def unlabeled_dialogue_paragraphs(lines):
@@ -309,2 +325,5 @@
     stats["turns_L"], stats["turns_A"] = len(l_turns), len(a_turns)
+    consecutive = consecutive_speaker_turns(main_lines)
+    if consecutive:
+        failures.append(f"FAILURE_SPEAKER_ORDER: consecutive same-speaker turns at {consecutive}")
     if not l_turns or not a_turns:
~~~~
~~~~diff
--- a/home/ubuntu/zenn-content/tests/test_article_check.py
+++ b/home/ubuntu/zenn-content/tests/test_article_check.py
@@ -58,1 +58,14 @@
+    def test_consecutive_same_speaker_turns_fail(self):
+        lines = ["**L**: 質問。", "**A**: 答え。", "**A**: 補足。", "**L**: 次の質問。"]
+        self.assertEqual([3], ARTICLE_CHECK.consecutive_speaker_turns(lines))
+
+    def test_alternating_speakers_pass(self):
+        lines = ["**L**: 質問。", "**A**: 答え。", "**L**: 次の質問。"]
+        self.assertEqual([], ARTICLE_CHECK.consecutive_speaker_turns(lines))
+
+    def test_labels_in_code_and_tables_do_not_create_turns(self):
+        lines = ["**L**: 質問。", "`" * 3 + "text", "**L**: サンプル。",
+                 "`" * 3, "| **L**: | **A**: |", "**A**: 答え。"]
+        self.assertEqual([], ARTICLE_CHECK.consecutive_speaker_turns(lines))
+
     def test_each_prose_paragraph_requires_its_own_label(self):
~~~~
回帰確認: 一時コピーで追加した3テストと既存テストを実行する。同一話者の連続が失敗し、交互の対話とコード・表中のラベルが許容されることを確認する。Deploy 後の新稿で検出動作を再確認する（未実施）。

## 2. 事実修正で A の概念名が消え、指摘が再発した

対象ファイル（VPS）: `/home/ubuntu/.openclaw/workspace-zenn-writer/AGENTS.md`

- 現状の問題: 11/30 の Tech Watch で fact の出典範囲の修正後に A の概念命名が消え、run 3 の style S-01 で再指摘され、run 4 まで要した。
- 原因: 同じ文に複数 reviewer の要求が及ぶ場合に、replacement 後も他方の要求を満たすか確認する手順がない。
- 対策と効果: fact の出典境界と style の意図を修正後に照合し、両立できるなら両方を残す。両立不能なら既存の stop condition を使い、再指摘を減らす。

~~~~diff
--- a/home/ubuntu/.openclaw/workspace-zenn-writer/AGENTS.md
+++ b/home/ubuntu/.openclaw/workspace-zenn-writer/AGENTS.md
@@ -31,2 +31,3 @@
 2. Task の「対象 id」の指摘だけを読む（それ以外の id は既に機械で解決済み）。Critical → 機械検査の failures → Must fix → Nice の順に対応を決める。指摘に `replacement` があればその文をそのまま使う
+2a. 同じ文に fact と style の指摘が及ぶ場合、replacement の適用後に他方の要求が消えていないか確認する。出典の範囲を守りつつ両立できるなら両方を満たす文にする。両立不能なら変更せず `conflicting-findings` を返す
 3. 直し方の優先順位: 削る ＞ 言い換える ＞ 書き足す。指摘に応えるために但し書き・注意書き・ヘッジ語を足さない
~~~~
回帰確認: 差分を一時コピーに適用し、新規手順と既存 stop condition が残ることを確認する。Deploy 後に同じ文への fact/style 指摘で両方が保持されるか確認する（未実施）。

## 3. 但し書きの削除後、同じ判断を二度続けて書いた

対象ファイル（VPS）: `/home/ubuntu/.openclaw/workspace-zenn-writer/AGENTS.md`

- 現状の問題: 12/02 の Tech Watch run 2 で「指示、道具、停止対象を人が区別できる」という同じ判断が続く二文に残り、style S-01 が再指摘した。
- 原因: 言い換え後の隣接文に意味の重複がないか確認する手順がない。
- 対策と効果: 変更箇所の前後一文を確認し、同じ対象・判断の重複は片方を削る。反復と字数増加を減らす。

~~~~diff
--- a/home/ubuntu/.openclaw/workspace-zenn-writer/AGENTS.md
+++ b/home/ubuntu/.openclaw/workspace-zenn-writer/AGENTS.md
@@ -38,2 +38,3 @@
 6. 書いた後に `python3 ~/zenn-content/scripts/article-check.py <slug>` を 1 回実行し、failures が残っていればもう一度だけ全文を `write` する。`stats.chars_main` を `chars_after` に入れる。増やさないのが原則（下限未達のときを除く）
+6a. 変更した文の前後一文を読み、同じ対象への同じ判断を言い換えて二度書いていないか確認する。重複なら片方を削る
 7. 最終応答は「何を直したか 2〜4 文」＋ `~/.openclaw/shared/schemas/writer-result.schema.json` 準拠の JSON を ```json フェンスで 1 つ
~~~~
回帰確認: 案2適用後の一時コピーに順次適用し、新規手順と既存の「削る ＞ 言い換える ＞ 書き足す」が残ることを確認する。Deploy 後に修正箇所の前後一文を点検する（未実施）。
