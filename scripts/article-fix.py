#!/usr/bin/env python3
"""article-fix.py — 対話記事（series.py のシリーズ）の決定的な自動修正（writer を呼ぶ前に機械で直せるものを直す）。

使い方:
    python3 scripts/article-fix.py <slug> [--reviews a.json b.json ...] [--rules PATH] [--dry-run] [--json-only]

やること（順番どおり。0 以外は frontmatter、コードブロック、インラインコード、URL、`>` 引用行、`## 今日の N 件` の一覧節（冒頭。次の `## ` 見出しまで）は触らない）:
0. frontmatter の emoji がそのシリーズの対応表（topic_emoji.py）に無ければ、タイトルの主題と本文から選び直す。
   MACHINE_PICKED のシリーズ（Learning Watch）は、表にあっても選んだ結果と違えば書き換える
0b. 20270102 以降の slug では、話者ラベルを `🟦 **L**：` `🟧 **A**：` にそろえる
1. エスケープされたバッククォート（\\`）を戻す
2. 引用ブロック末尾の「空の > 行 + > 出典名」をブロック外の「出典: 名前」に移す
3. writing-rules.md「## 定訳（自動置換）」の `english → 日本語` を単語境界で置換（小文字表記の語だけ。大文字始まりは固有名詞とみなして触らない）
4. writing-rules.md「## 効く の言い換え（自動置換）」の対を書いてある順に置換
5. --reviews で渡した review JSON の指摘に `replacement` があり、`quote` が本文に 1 回だけ現れるものを置換

出力: 人が読める行のあと、最後の行に JSON 1 行。終了コードは 0（検査と同じく、結果は JSON で伝える）。
記事が無いとき、slug が series.py に無いシリーズのときは {"changed": false, "error": "..."} を出して 2。
標準ライブラリのみ。ネットワークに出ない。
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # importlib で読み込まれても topic_emoji と series を見つける
import series
import topic_emoji

REPO = Path(__file__).resolve().parents[1]
DEFAULT_RULES = Path(os.path.expanduser("~/.openclaw/shared/knowledge/writing-rules.md"))
PROTECT_RE = re.compile(r"(`[^`\n]*`|https?://[^\s)>\]」』]+)")
FINAL_LIST_RE = re.compile(r"^## 今日の\s*\d+\s*件")


def read_pairs(rules_path, heading):
    """`## <heading>` 節の `- a → b` 行を [(a, b), ...] で返す（書いてある順）。"""
    if not rules_path or not Path(rules_path).exists():
        return []
    pairs, inside = [], False
    for line in Path(rules_path).read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            inside = line[3:].strip().startswith(heading)
            continue
        if inside and line.startswith("- ") and "→" in line:
            a, b = line[2:].split("→", 1)
            pairs.append((a.strip(), b.strip()))
    return pairs


def read_items(rules_path, heading):
    if not rules_path or not Path(rules_path).exists():
        return []
    items, inside = [], False
    for line in Path(rules_path).read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            inside = line[3:].strip().startswith(heading)
            continue
        if inside and line.startswith("- "):
            items.append(line[2:].strip())
    return items


LIST_SENTINEL = "<!-- `TECH-WATCH-LIST-SENTINEL` -->"  # 一覧節の位置を示す仮の行。インラインコードなので置換の対象外


def split_article(text):
    """frontmatter, 本文行, 一覧節（「## 今日の N 件」から次の `## ` 見出しの手前まで）に分ける。
    一覧節は冒頭にあるので、本文行の中では LIST_SENTINEL 1 行で場所を示す。"""
    fm = ""
    body = text
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            fm, body = text[: end + 5], text[end + 5:]
    lines = body.split("\n")
    idx = next((i for i, l in enumerate(lines) if FINAL_LIST_RE.match(l)), None)
    if idx is None:
        return fm, lines, []
    end = next((i for i in range(idx + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return fm, lines[:idx] + [LIST_SENTINEL] + lines[end:], lines[idx:end]


def join_article(fm, main_lines, list_lines):
    if LIST_SENTINEL in main_lines:
        i = main_lines.index(LIST_SENTINEL)
        main_lines = main_lines[:i] + list_lines + main_lines[i + 1:]
    return fm + "\n".join(main_lines)


def fix_emoji(fm, body, run):
    """emoji を title の主題（run.head の後ろ）と本文から選んだ emoji に差し替える。

    差し替えるのは、そのシリーズの表に無いとき（旧定型の 🎙️ など）と、MACHINE_PICKED のシリーズで選んだ結果と違うとき。
    """
    key = run.series.key
    m = re.search(r'^emoji:\s*"?([^"\n]*)"?\s*$', fm, flags=re.M)
    if not m:
        return fm, None
    cur = m.group(1).strip()
    t = re.search(r'^title:\s*"?' + re.escape(run.head) + r':\s*(.*?)"?\s*$', fm, flags=re.M)
    new = topic_emoji.pick(t.group(1) if t else "", body, key)
    if topic_emoji.is_allowed(cur, key) and (key not in topic_emoji.MACHINE_PICKED or topic_emoji.same(cur, new)):
        return fm, None
    return fm[:m.start()] + f'emoji: "{new}"' + fm[m.end():], {"from": cur, "to": new}


VISUAL_FROM = "20270102"  # article-check.py の VISUAL_FROM と同じ
SPEAKER_LABEL_RE = re.compile(r"^(?:[🟦🟧]\s*)?\*\*([LA])\*\*\s*[:：]\s*")


def color_speakers(lines):
    """行頭の話者ラベルを「🟦 **L**：」「🟧 **A**：」にそろえる。コードブロックの中は触らない。"""
    out, n, in_fence = [], 0, False
    for l in lines:
        if l.strip().startswith("```"):
            in_fence = not in_fence
        new = l if in_fence else SPEAKER_LABEL_RE.sub(lambda m: {"L": "🟦", "A": "🟧"}[m[1]] + f" **{m[1]}**：", l)
        n += new != l
        out.append(new)
    return out, n


def count_chars(lines):
    text = "\n".join(lines)
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    return len(re.sub(r"\s+", "", text))


JA_SPACE_RE = re.compile(r"(?<=[^\x00-\x7F]) (?=[^\x00-\x7F])")


def tighten_japanese_spaces(text):
    """日本語と日本語の間の半角空白を詰める（「人の介在 を」「仮想マシン を」のような、訳した後に残る空白）。
    英数字が絡む空白（「2〜3 行」「Anthropic 枠」）は触らない。"""
    return JA_SPACE_RE.subn("", text)


def unescape_backticks(lines):
    n = 0
    out = []
    for l in lines:
        if "\\`" in l:
            n += l.count("\\`")
            l = l.replace("\\`", "`")
        out.append(l)
    return out, n


def move_quote_sources(lines):
    """引用ブロックが `>`（空）+ `> 出典名` で終わっていたら、ブロック外の `出典: 名前` に移す。"""
    out, n, i = [], 0, 0
    while i < len(lines):
        if lines[i].startswith(">"):
            j = i
            while j < len(lines) and lines[j].startswith(">"):
                j += 1
            block = lines[i:j]
            if (len(block) >= 3 and block[-2].strip() == ">"
                    and re.match(r"^>\s*\S", block[-1])):
                name = re.sub(r"^(出典|Source)\s*[:：]\s*", "", block[-1][1:].strip())
                if len(name) <= 40 and not re.search(r"[。.!?！？]$", name):
                    out.extend(block[:-2])
                    out.append("")
                    out.append("出典: " + name)
                    n += 1
                    i = j
                    continue
            out.extend(block)
            i = j
        else:
            out.append(lines[i])
            i += 1
    return out, n


def transform_prose(lines, fn):
    """コードブロック、`>` 行、インラインコード、URL を除いた文章部分だけに fn を適用する。fn は (text) -> (text, count)。"""
    out, total, in_fence = [], 0, False
    for l in lines:
        if l.strip().startswith("```"):
            in_fence = not in_fence
            out.append(l)
            continue
        if in_fence or l.startswith(">"):
            out.append(l)
            continue
        pieces = PROTECT_RE.split(l)
        for k in range(0, len(pieces), 2):
            pieces[k], c = fn(pieces[k])
            total += c
        out.append("".join(pieces))
    return out, total


ENGLISH_WORD = r"[A-Za-z][A-Za-z0-9\-]*"
# 直前が「英単語 + 空白」、直後が「空白 + 英単語」なら、その語は英語名詞句の一部（tool call, coding agent）。
# 一部だけ置換すると「道具call」「codingエージェント」のような連結語になるので置換しない。句全体は writer が訳す
PART_OF_PHRASE_BEFORE = re.compile(ENGLISH_WORD + r" $")
PART_OF_PHRASE_AFTER = re.compile(r"^ " + ENGLISH_WORD)


def glossary_fn(pairs, keep):
    keep_l = {k.lower() for k in keep}
    ordered = sorted(((a, b) for a, b in pairs if a.lower() not in keep_l), key=lambda p: -len(p[0]))
    compiled = [(re.compile(r"(?<![A-Za-z0-9_\-])" + re.escape(a) + r"(?![A-Za-z0-9_\-])"), b) for a, b in ordered]
    hits = {}
    compound_skipped = {}

    def fn(text):
        c = 0
        for rx, b in compiled:
            def sub(m):
                nonlocal c
                before, after = text_ref[0][: m.start()], text_ref[0][m.end():]
                if PART_OF_PHRASE_BEFORE.search(before) or PART_OF_PHRASE_AFTER.match(after):
                    # 句全体を控える（前後の英単語をつなげた最長の並び）
                    left = re.search(r"((?:" + ENGLISH_WORD + r" )+)$", before)
                    right = re.match(r"((?: " + ENGLISH_WORD + r")+)", after)
                    phrase = ((left.group(1) if left else "") + m.group(0) + (right.group(1) if right else "")).strip()
                    compound_skipped[phrase] = compound_skipped.get(phrase, 0) + 1
                    return m.group(0)
                c += 1
                hits[rx.pattern] = hits.get(rx.pattern, 0) + 1
                return "\x00" + b + "\x01"
            text_ref = [text]
            text = rx.sub(sub, text)
        # 置換した日本語と隣の日本語の間の空白だけ詰める（英単語との間は詰めない。連結語を作らないため）
        text = re.sub(r"(?<=[^\x00-\x7F]) \x00", "\x00", text)
        text = re.sub(r"\x01 (?=[^\x00-\x7F])", "\x01", text)
        return text.replace("\x00", "").replace("\x01", ""), c
    return fn, hits, compound_skipped


def banned_fn(pairs):
    def fn(text):
        c = 0
        for a, b in pairs:
            k = text.count(a)
            if k:
                text = text.replace(a, b)
                c += k
        return text, c
    return fn


def apply_reviews(main_text, review_paths):
    applied, skipped = [], []
    for p in review_paths:
        try:
            d = json.loads(Path(p).read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            skipped.append({"id": Path(p).name, "reason": "unreadable: %s" % e})
            continue
        for sev in ("critical", "must_fix"):
            for f in d.get(sev) or []:
                fid = f.get("id", "?")
                rep = f.get("replacement")
                quote = f.get("quote") or ""
                if not rep:
                    skipped.append({"id": fid, "reason": "no replacement"})
                    continue
                k = main_text.count(quote) if quote else 0
                if k == 0:
                    skipped.append({"id": fid, "reason": "quote not found"})
                elif k > 1:
                    skipped.append({"id": fid, "reason": "quote ambiguous"})
                else:
                    main_text = main_text.replace(quote, rep)
                    applied.append(fid)
    return main_text, applied, skipped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("slug")
    ap.add_argument("--reviews", nargs="*", default=[])
    ap.add_argument("--rules", default=str(DEFAULT_RULES))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json-only", action="store_true")
    args = ap.parse_args()

    run = series.of_slug(args.slug)
    if run is None:
        error = f"slug must be YYYYMMDD-<series>. Known series: {', '.join(series.keys())}"
        print(json.dumps({"changed": False, "error": error}, ensure_ascii=False))
        return 2

    path = REPO / "articles" / f"{args.slug}.md"
    if not path.exists():
        print(json.dumps({"changed": False, "error": f"file not found: {path}"}, ensure_ascii=False))
        return 2
    original = path.read_text(encoding="utf-8")
    fm, main_lines, list_lines = split_article(original)
    before = count_chars([l for l in main_lines if l != LIST_SENTINEL])
    result = {"changed": False, "glossary": 0, "banned": 0, "markdown": 0, "applied": [], "skipped": [],
              "chars_main_before": before, "chars_main_after": before}
    if not Path(args.rules).exists():
        result["warning"] = f"rules file not found ({args.rules}); glossary and banned-word steps skipped"

    fm, result["emoji"] = fix_emoji(fm, original[len(fm):], run)
    result["speakers"] = 0
    if args.slug[:8] >= VISUAL_FROM:
        main_lines, result["speakers"] = color_speakers(main_lines)
    main_lines, n1 = unescape_backticks(main_lines)
    main_lines, n2 = move_quote_sources(main_lines)
    main_lines, n3 = transform_prose(main_lines, tighten_japanese_spaces)
    result["markdown"] = n1 + n2 + n3

    gfn, ghits, compound_skipped = glossary_fn(read_pairs(args.rules, "定訳（"), read_items(args.rules, "英語のままにする語"))
    main_lines, result["glossary"] = transform_prose(main_lines, gfn)
    # 英語句の一部なので置換を見送った語句（writer が句ごと訳す）
    result["compound_skipped"] = [{"phrase": k, "n": v} for k, v in sorted(compound_skipped.items(), key=lambda kv: -kv[1])]
    main_lines, result["banned"] = transform_prose(main_lines, banned_fn(read_pairs(args.rules, "効く")))

    main_text = "\n".join(main_lines)
    if args.reviews:
        main_text, result["applied"], result["skipped"] = apply_reviews(main_text, args.reviews)
    main_lines = main_text.split("\n")

    new_text = join_article(fm, main_lines, list_lines)
    result["chars_main_after"] = count_chars([l for l in main_lines if l != LIST_SENTINEL])
    result["changed"] = new_text != original
    if result["changed"] and not args.dry_run:
        path.write_text(new_text, encoding="utf-8")

    if not args.json_only:
        print(f"{'DRY ' if args.dry_run else ''}{'CHANGED' if result['changed'] else 'NO CHANGE'}  {args.slug}  "
              f"glossary={result['glossary']} banned={result['banned']} markdown={result['markdown']} "
              f"applied={result['applied']} chars={before}->{result['chars_main_after']}")
        if result["emoji"]:
            print(f"  emoji: {result['emoji']['from']} -> {result['emoji']['to']}")
        for item in result["compound_skipped"]:
            print(f"  compound (not replaced): {item['phrase']} x{item['n']}")
        for pat, k in sorted(ghits.items(), key=lambda kv: -kv[1]):
            word = re.sub(r"^\(\?<!.*?\)|\(\?!.*?\)$", "", pat).replace("\\", "")
            print(f"  glossary: {word} x{k}")
        for s in result["skipped"]:
            print(f"  skipped: {s['id']} ({s['reason']})")
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
