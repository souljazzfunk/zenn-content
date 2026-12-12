#!/usr/bin/env python3
"""publish-guard.py — 日付を過ぎた記事が Zenn で遅れて公開される push を止める（~/zenn-content/.git/hooks/pre-push から呼ぶ）。

Zenn は main への push を受けるたびに、ツリーの `published: true` の記事を全部デプロイし直す（変わったファイルだけではない。
2026-12-08 19:54 のハーネス同期の push が、上限で弾かれていた 20261208-learning-watch を 14 時間遅れで公開した）。
そこで main への push は、push 後のツリー全体で「日付が今日（JST）より前の `published: true` は全部 Zenn で公開中」を
満たすときだけ通す（zenn-published.py の stale）。Zenn の公開状態が取れない・Zenn のユーザーが分からないときは、
満たすと言えないので止める。決まりは ~/.openclaw/workspace/scripts/zenn-published.py の先頭。
止めたら理由を stderr に出して exit 1。
"""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ZP_PATH = Path(os.environ.get("ZENN_PUBLISHED", Path.home() / ".openclaw/workspace/scripts/zenn-published.py"))
ZERO = "0" * 40


def git(*args):
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True)


def show(rev, path):
    r = git("show", f"{rev}:{path}")
    return r.stdout if r.returncode == 0 else ""


def blocked(zp, local, day, now, snap):
    """push 後のツリー local で、日付を過ぎたのに Zenn で公開されていない `published: true` の記事への理由の一覧。
    snap は Zenn の snapshot を返す関数（遅延。日付を過ぎた `published: true` が無ければ呼ばない）。"""
    names = [n for n in git("ls-tree", "--name-only", local, "articles/").stdout.split() if n.endswith(".md")]
    articles = {Path(n).stem: show(local, n) for n in names}
    if not any(zp.front(t)[0] and zp.is_past_day(s, day) for s, t in articles.items()):
        return []
    try:
        state = snap()
    except (zp.Unknown, OSError) as e:
        return [f"Zenn の公開状態が取れず、日付を過ぎた published: true の記事が公開中か確かめられない（{e}）"]
    return [f"{s}: 日付を過ぎたのに Zenn で公開されていない（このまま push すると遅れて公開される）"
            for s in zp.stale(articles, state, day, now)]


def main():
    spec = importlib.util.spec_from_file_location("zp", ZP_PATH)
    zp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(zp)
    cache = []

    def snap():
        if not cache:
            cache.append(zp.snapshot(zp.USER_FILE.read_text().strip()))
        return cache[0]

    bad = []
    for line in sys.stdin:
        parts = line.split()
        if len(parts) == 4 and parts[1] != ZERO and parts[2] == "refs/heads/main":
            bad += blocked(zp, parts[1], zp.today(), zp.now(), snap)
    if bad:
        print("publish-guard: 日付を過ぎた記事が Zenn で遅れて公開される push を止めた（当日公開の決まり）:", file=sys.stderr)
        for b in bad:
            print("  " + b, file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
