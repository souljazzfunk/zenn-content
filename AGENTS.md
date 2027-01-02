# zenn-content — AGENTS.md（このリポジトリで作業するすべてのエージェントの規約）

## Deliverable

- 公開物は `articles/*.md` だけ。Zenn は `articles/` と `books/` しか読まないので、`scripts/` と `ops/` は公開に影響しない
- 定期ジョブの対話記事は `articles/YYYYMMDD-<series>.md`（`<series>` は `scripts/series.py` の表にあるシリーズの key）。文体・構成・frontmatter は `~/.openclaw/shared/knowledge/zenn-style.md` が正本

## 誰が何を書くか（one writer, many readers）

| パス | 書く | 読む |
|---|---|---|
| `articles/<slug>.md` | 初稿: 定期ジョブ（main）。修正: `zenn-writer` のみ | 全員 |
| `ops/agent-state.md`, `ops/run-log.md` | main（Andy）のみ | 全員 |
| `scripts/`, `tests/`, この `AGENTS.md` | life-automation（`openclaw/fleet/zenn-content/`）が正本。Deploy が写しを置いて commit する。誰も VPS 上で直接直さない（読み取り専用。直すと次の Deploy が DRIFT で止まる） | 全員 |
| `ops/proposals/<YYYY-MM-DD>-<要約>.md` | main（Andy）。承認された harness の変更案を置く | 人・Claude Code（life-automation に取り込み、`openclaw/fleet/shared/knowledge/harness-proposals.md` に 1 行足す） |

## Evidence policy

- 記事本文の主張は、冒頭「## 今日の N 件」の URL と、本文の参考記事（`📎` の行の次に URL を置いたもの。3 件まで）に基づく。出典に書いていないことを事実として書かない
- 推測は「たぶん」「だと思う」「私の予想では」を付ける。確認できないことは削る。但し書きで残さない
- 本文中に URL を置くなら、冒頭一覧にあるものか参考記事だけ

## Anti-bloat（ループが静かに壊すもの、のドキュメント版）

- レビュー指摘に応えるために注意書き・補足・ヘッジ語を足さない。直すか削る
- 修正で本文の文字数を増やさない。原則は同じかそれ以下（上限は修正前の 1.05 倍。修正前が下限 3000 字未満なら上限は 6000 字で、出典にある事実で 3000 字以上にする）
- 同じ概念に別の言い方を増やさない

## Safety

- `published` を `true` にするのは、レビュー合格時の `ops-record.py --publish`（main）と、人の Telegram 指示（zenn-publish ルール）だけ。writer と reviewer は触らない。`published_at` は人の指示でだけ変える
- git の commit / push は main だけが行う。writer と reviewer は行わない
- 他人の所有パスを直さない。気付いたことは自分の出力（JSON の `notes`）に書いて main に渡す
- `articles/` の他の記事、`books/`、`.git/` を触らない

## 検査

- `python3 scripts/article-check.py <slug>` が外部シグナル。最後の行の JSON を使う。PASS でも reviewer の Critical か Must fix が残っていれば不合格（合格は Critical 0 かつ Must fix 0）
- 表現ルール（禁止語）は `~/.openclaw/shared/knowledge/writing-rules.md` が正本。ここに二重に書かない
