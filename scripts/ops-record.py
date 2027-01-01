#!/usr/bin/env python3
"""ops-record.py — レビューループの記録（run-log.md、agent-state.md）と commit/push を 1 コマンドで行う。

使い方:
    python3 scripts/ops-record.py --slug S --run N --trigger cron --sha 02357e3ca963 --check PASS \
        --fact "0/0/0/0" --style "0/1/0" --writer "changed true / addressed [S-01] / chars 5044 → 4468" \
        --result stop --harness "なし" [--glossary "added [...] / fixed [...]"] [--decision-file PATH] [--commit "Review stop (run N): title"] [--publish] [--no-push]

- run-log.md の末尾に Run ブロックを追記する（時刻は JST の現在時刻）
- agent-state.md の `## Last run` を書き換える。--decision-file があれば `## Needs human decision` の先頭にその内容を足す。
  `## Next run` は result=stop なら「なし（<slug> は見直しても基準に届かず、公開しない）」、pass なら「なし（<slug> は公開可）」、continue なら「<slug> の次の Run」
- --publish があれば（result=pass のときだけ有効）commit の前に記事 frontmatter の `published: false` を `true` にする。既に true なら何もしない
  当日公開の決まり（~/.openclaw/workspace/scripts/zenn-published.py の先頭）に従う:
  - slug の日付が今日（JST）より前なら公開しない（error を返し、記録も commit もしない）
  - 日付が過ぎて Zenn で読めない他の記事を `published: false` に戻し、同じ commit に入れる（`expired`）。
    残すと次のデプロイで先に公開され、今日の記事が上限で弾かれる
  - 直近の公開から 24 時間 1 分たっていなければ `published: false` のまま、その時刻を state/zenn-deferred.json に残す
    （`deferred_until`）。時刻を過ぎたら zenn-live-watch.py --release が `published: true` にして push する。
    未来の `published_at` を付けて先に push しても、Zenn は push の時点で上限を判定して弾く（台帳 F191）。
    その時刻が記事の日付を越えるなら公開しない（`published_set: false`、error）
- --commit があれば articles/<slug>.md と ops/ を add して commit し、--no-push が無ければ push する
- --publish で push まで成功したら、~/.openclaw/workspace/scripts/zenn-published.py <slug> --wait 180 で Zenn の一覧 API を読み、
  結果を `live` に入れる（true: 読める / false: 読めない / null: 判定不能）。公開の成否はこの値で判断する
- 最後の行に JSON 1 行: {"run_log": true, "agent_state": true, "published_set": bool, "deferred_until": "YYYY-MM-DD HH:MM"|null,
  "expired": [slug], "committed": "<sha>|null", "pushed": bool, "live": bool|null, "error": "..."}
標準ライブラリのみ。
"""
import argparse
import datetime
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import series

REPO = Path(__file__).resolve().parents[1]
JST = datetime.timezone(datetime.timedelta(hours=9))
ZP_PATH = Path(os.environ.get("ZENN_PUBLISHED", Path.home() / ".openclaw/workspace/scripts/zenn-published.py"))
TRIGGER_LABEL = {
    "telegram": "telegram（人の指示）",
    "cron": "cron（isolated セッションで起動された）",
    **{key: f"{key}（定期ジョブ内）" for key in series.keys()},
    "manual": "manual",
}


def replace_section(text, heading, body_lines):
    """`## <heading>` 節の本文を body_lines に置き換える。節が無ければ末尾に足す。"""
    lines = text.split("\n")
    start = next((i for i, l in enumerate(lines) if l.strip() == "## " + heading), None)
    if start is None:
        return text.rstrip("\n") + "\n\n## " + heading + "\n\n" + "\n".join(body_lines) + "\n"
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    new = lines[: start + 1] + [""] + body_lines + [""] + lines[end:]
    return "\n".join(new)


def prepend_to_section(text, heading, block_lines):
    lines = text.split("\n")
    start = next((i for i, l in enumerate(lines) if l.strip() == "## " + heading), None)
    if start is None:
        return replace_section(text, heading, block_lines)
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    body = lines[start + 1:end]
    # 「（なし）」のプレースホルダーは消す
    body = [l for l in body if l.strip() not in ("- （なし）", "-（なし）")]
    new = lines[: start + 1] + [""] + block_lines + [""] + [l for l in body if l.strip() != ""] + [""] + lines[end:]
    return "\n".join(new)


def git(args, check=True):
    return subprocess.run(["git", "-C", str(REPO)] + args, capture_output=True, text=True, check=check)


def load_zp():
    spec = importlib.util.spec_from_file_location("zp", ZP_PATH)
    zp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(zp)
    return zp


def zenn_user(zp):
    try:
        return zp.USER_FILE.read_text().strip()
    except OSError:
        return None


def verify_live(slug):
    """Zenn の一覧 API で公開を確かめる。push 成功や frontmatter は公開の証拠にしない。"""
    script = Path.home() / ".openclaw/workspace/scripts/zenn-published.py"
    r = subprocess.run(["python3", str(script), slug, "--wait", "180"], capture_output=True, text=True)
    try:
        res = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None, (r.stdout + r.stderr).strip()[-300:]
    return res.get("published"), res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug", required=True)
    ap.add_argument("--run", required=True, type=int)
    ap.add_argument("--trigger", required=True, choices=list(TRIGGER_LABEL))
    ap.add_argument("--sha", required=True, help="sha256sum の先頭 12 桁")
    ap.add_argument("--check", required=True, help='"PASS" または "FAIL (failures を , 区切り)"')
    ap.add_argument("--fact", required=True, help='"Critical/Must fix/Nice/unreachable" 例: 0/3/2/1。無効なら "無効: 理由"')
    ap.add_argument("--style", required=True, help='"Critical/Must fix/Nice" 例: 0/10/0。無効なら "無効: 理由"')
    ap.add_argument("--writer", default="呼んでいない")
    ap.add_argument("--autofix", default="", help='article-fix.py の要約 例: "glossary 36 / banned 1 / markdown 11 / applied [S-03]"')
    ap.add_argument("--result", required=True, choices=["pass", "continue", "stop"])
    ap.add_argument("--harness", default="なし")
    ap.add_argument("--glossary", default="", help='glossary-update.py の要約 例: "added [test suite→テストスイート] / fixed [] / skipped 2"')
    ap.add_argument("--decision-file", default=None)
    ap.add_argument("--commit", default=None)
    ap.add_argument("--publish", action="store_true", help="result=pass のとき published: false → true にしてから commit する")
    ap.add_argument("--no-push", action="store_true")
    args = ap.parse_args()

    out = {"run_log": False, "agent_state": False, "published_set": False, "deferred_until": None, "expired": [],
           "previous": None,
           "committed": None, "pushed": False, "live": None}
    if args.publish and args.result != "pass":
        out["error"] = "--publish は --result pass のときだけ使える"
        print(json.dumps(out, ensure_ascii=False))
        return 2
    zp = load_zp() if args.publish else None
    if zp and zp.is_past_day(args.slug, zp.today()):
        out["error"] = f"{args.slug} は今日（{zp.today()}）より前の日付の記事なので公開しない"
        print(json.dumps(out, ensure_ascii=False))
        return 2
    now = datetime.datetime.now(JST).strftime("%Y-%m-%d %H:%M JST")

    def fmt(label, v, names):
        if v.startswith("無効"):
            return f"{label}: {v}"
        parts = [x.strip() for x in v.split("/")]
        if len(parts) != len(names):
            return f"{label}: {v}"
        # "Critical 0 / Must fix 2" のようにラベル付きで渡されても二重にしない
        parts = [re.sub(r"^(Critical|Must fix|Nice|unreachable)\s*", "", x).strip() for x in parts]
        return f"{label}: " + " / ".join(f"{n} {x}" for n, x in zip(names, parts))

    fact_line = fmt("fact", args.fact, ["Critical", "Must fix", "Nice", "unreachable"])
    style_line = fmt("style", args.style, ["Critical", "Must fix", "Nice"])

    block = [
        f"## Run {args.run} ({now}) {args.slug}",
        f"- Trigger: {TRIGGER_LABEL[args.trigger]}",
        f"- article_sha: {args.sha}",
        f"- check: {args.check}",
    ]
    if args.autofix:
        block.append(f"- autofix: {args.autofix}")
    block += [f"- {fact_line}", f"- {style_line}"]
    if args.glossary:
        block.append(f"- glossary: {args.glossary}")
    block += [f"- writer: {args.writer}", f"- Result: {args.result}",
              f"- Harness change 候補: {args.harness}"]

    run_log = REPO / "ops" / "run-log.md"
    text = run_log.read_text(encoding="utf-8") if run_log.exists() else "# run-log\n"
    run_log.write_text(text.rstrip("\n") + "\n\n" + "\n".join(block) + "\n", encoding="utf-8")
    out["run_log"] = True

    state = REPO / "ops" / "agent-state.md"
    s = state.read_text(encoding="utf-8") if state.exists() else "# ops/agent-state.md\n"
    last = [f"- {now} / {args.slug} / Run {args.run} / {args.result}", f"- check: {args.check}",
            f"- {fact_line}", f"- {style_line}", f"- writer: {args.writer}"]
    s = replace_section(s, "Last run", last)
    if args.decision_file:
        dec = Path(args.decision_file).read_text(encoding="utf-8").rstrip("\n").split("\n")
        s = prepend_to_section(s, "Needs human decision", dec)
    nxt = {"stop": f"- なし（{args.slug} は見直しても基準に届かず、公開しない）",
           "pass": (f"- なし（{args.slug} はレビュー合格で公開処理をした。公開の確認は ops-record の live と zenn-live-watch）" if args.publish
                    else f"- なし（{args.slug} はレビュー合格。公開しなかった）"),
           "continue": f"- {args.slug} の Run {args.run + 1}（進行中）"}[args.result]
    s = replace_section(s, "Next run", [nxt])
    state.write_text(s, encoding="utf-8")
    out["agent_state"] = True

    if args.publish:
        user = zenn_user(zp)
        try:
            snap = zp.snapshot(user) if user else None
        except zp.Unknown as e:
            snap, out["zenn_unknown"] = None, str(e)
        if snap is None:
            out.setdefault("zenn_unknown", "zenn user unknown")
        else:
            out["expired"] = zp.expire_stale(REPO / "articles", snap, zp.today(), exclude={args.slug})
            # 延期した公開や期限切れの結果は夜には誰にも届かない（台帳 F186 で夜の通知は止めた）。朝の報告に載せる
            past = sorted(p.stem for p in (REPO / "articles").glob("*.md") if zp.is_past_day(p.stem, zp.today()))
            if past:
                out["previous"] = {"slug": past[-1], "live": past[-1] in snap}
        art = REPO / "articles" / f"{args.slug}.md"
        a = art.read_text(encoding="utf-8")
        m = re.match(r"^---\n(.*?)\n---\n", a, flags=re.S)
        if m and re.search(r"^published:\s*false\s*$", m.group(1), flags=re.M):
            # 公開状態が取れないまま公開すると上限で弾かれる（台帳 F233）。--release が後で確かめ直す
            slot = (zp.now() + datetime.timedelta(minutes=zp.RETRY_MIN) if snap is None
                    else zp.next_slot(zp.last_published_at(snap, zp.now()), zp.now()))
            day = zp.slug_day(args.slug)
            if slot and day and slot.date() > day:
                out["error"] = (f"直近の公開から 24 時間たつのが {slot:%Y-%m-%d %H:%M} で、{args.slug} の日付を越えるので"
                                "公開しない（前日以前の記事は公開しない）")
            elif slot:
                zp.defer(args.slug, zp.front(a)[2], slot)
                out["deferred_until"] = slot.strftime("%Y-%m-%d %H:%M")
            else:
                art.write_text(zp.set_published(a, True), encoding="utf-8")
                out["published_set"] = True

    if args.commit:
        try:
            git(["add", f"articles/{args.slug}.md", "ops/run-log.md", "ops/agent-state.md"]
                + [f"articles/{s}.md" for s in out["expired"]])
            r = git(["commit", "-m", args.commit], check=False)
            if r.returncode != 0 and "nothing to commit" not in r.stdout + r.stderr:
                out["error"] = (r.stdout + r.stderr).strip()[-400:]
            else:
                out["committed"] = git(["rev-parse", "--short", "HEAD"]).stdout.strip()
                if not args.no_push:
                    pushed_at = zp.now() if zp else None
                    r = git(["push"], check=False)
                    out["pushed"] = r.returncode == 0
                    if r.returncode != 0:
                        out["error"] = (r.stdout + r.stderr).strip()[-400:]
                    elif args.publish and out["published_set"] and zp.front(
                            (REPO / "articles" / f"{args.slug}.md").read_text(encoding="utf-8"))[0]:
                        out["live"], out["live_check"] = verify_live(args.slug)
                        if out["live"] is False:
                            try:
                                out["live_reason"] = zp.why_not_live(zp.snapshot(user), pushed_at)
                            except zp.Unknown:
                                out["live_reason"] = "unknown"
                            if out["live_reason"] == "held_by_zenn":
                                out["confirm_url"] = zp.DEPLOYS
        except subprocess.CalledProcessError as e:
            out["error"] = (e.stdout + e.stderr).strip()[-400:]
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
