"""hn-top.py — Hacker News で点数の高い AI 関連の記事を、Tech Watch の「大きなニュース枠」の候補として出す。

    python3 ~/zenn-content/scripts/hn-top.py [--days 3] [--min-points 300]

watch/tech-watch.crawl.md の Step 1 が exec で呼ぶ。HN Algolia API（認証なし）から、直近 --days 日に投稿され
点数が --min-points 以上の story を取り、タイトルが AI の語に当たるものだけを点数の高い順に出す。
出力は 1 行 1 件の JSON（title, url, hn_url, points, comments, created）。候補を出すだけで、
載せるかどうか（「明らかに大きな変化」か）は crawl.md の基準でエージェントが決める。
取得に失敗したら標準エラーに 1 行書いて終了コード 1。標準ライブラリのみ。
"""
import argparse
import json
import re
import sys
import time
import urllib.request

API = "https://hn.algolia.com/api/v1/search_by_date"

# 大文字小文字を区別する語（"ai" や "agi" は略語以外の綴りにも出る）
CASED = ["AI", r"A\.I\.", "AGI", "xAI"]
# 区別しない語
UNCASED = [
    r"LLMs?", r"GPT[\w.-]*", "ChatGPT", "OpenAI", "Anthropic", "Claude", "Gemini", "DeepMind", "Llama",
    "Mistral", "DeepSeek", "Qwen", "Grok", "Copilot", "Codex", "Sora", r"Hugging ?Face", "Nvidia",
    r"transformers?", "neural", "machine learning", "deep learning", r"language models?",
    r"foundation models?", r"frontier models?", r"reasoning models?", r"agents?", "agentic",
    r"fine-?tun\w*", "superintelligence", r"chatbots?",
]
EDGE_L, EDGE_R = r"(?<![\w-])(?:", r")(?![\w-])"
CASED_RE = re.compile(EDGE_L + "|".join(CASED) + EDGE_R)
UNCASED_RE = re.compile(EDGE_L + "|".join(UNCASED) + EDGE_R, re.IGNORECASE)


def is_ai(title):
    return bool(CASED_RE.search(title) or UNCASED_RE.search(title))


def query_url(now, days, min_points):
    since = int(now - days * 86400)
    return f"{API}?tags=story&hitsPerPage=1000&numericFilters=created_at_i%3E{since},points%3E%3D{min_points}"


def pick(hits, min_points):
    rows = []
    for h in hits:
        title = h.get("title") or ""
        points = h.get("points") or 0
        if points < min_points or not is_ai(title):
            continue
        hn_url = f"https://news.ycombinator.com/item?id={h.get('objectID')}"
        rows.append({
            "title": title,
            "url": h.get("url") or hn_url,
            "hn_url": hn_url,
            "points": points,
            "comments": h.get("num_comments") or 0,
            "created": h.get("created_at", ""),
        })
    rows.sort(key=lambda r: r["points"], reverse=True)
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=3)
    ap.add_argument("--min-points", type=int, default=300)
    args = ap.parse_args(argv)
    url = query_url(time.time(), args.days, args.min_points)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "tech-watch"})
        with urllib.request.urlopen(req, timeout=30) as r:
            hits = json.load(r).get("hits", [])
    except Exception as e:  # noqa: BLE001 — 取得の失敗は理由を 1 行出して止める
        print(f"hn-top: 取得に失敗（{type(e).__name__}: {e}）", file=sys.stderr)
        return 1
    for row in pick(hits, args.min_points):
        print(json.dumps(row, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
