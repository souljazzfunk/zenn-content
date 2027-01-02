#!/usr/bin/env python3
"""article-check.py — 対話記事（series.py のシリーズ）の機械検査（外部シグナル）。

使い方:
    python3 scripts/article-check.py <slug> [--seen PATH] [--rules PATH] [--json-only]

- slug は articles/<slug>.md のファイル名（拡張子なし）。シリーズは slug で決める（YYYYMMDD-<series>）
- series.py に無いシリーズの slug は不合格にする（FAILURE_SLUG_FORMAT, exit 1）。検査を飛ばして合格にはしない（台帳 F211）
- 検査項目は docs 化を兼ねて FAILURE_* / WARNING_* の定数名で読める
- 出力: 人が読める行のあと、最後の行に JSON 1 行
- 終了コード: pass なら 0、failures があれば 1、series.py にあるシリーズの記事が無ければ 2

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

# 閾値（変えるときは zenn-style.md と合わせる）
CHARS_MIN, CHARS_MAX = 3000, 7000
L_AVG_MAX = 240
H2_MIN, H2_MAX = 3, 5
HEDGE_PER_1000_MAX = 3.0
A_NUMBERED_LISTS_MAX = 1
FILM_LOOKBACK = 10  # L の映画が重なっていないかを見る、直前の対話記事の本数

FALLBACK_BANNED = ["片手落ち", "めくら判", "つんぼ桟敷", "気違い", "キチガイ", "精神分裂", "色盲的", "痴呆", "白痴", "外人",
                   "効く", "効い", "効き", "効か", "効け"]  # 末尾 5 つは動詞「効く」の活用形（効果・有効・効率には当たらない）
FALLBACK_SLANG = ["刺さる", "ハマる", "やばい", "ヤバい", "爆速", "秒で", "ぶっちゃけ", "ガチで", "マジで", "神機能", "一択", "知見", "いい感じ", "エモい", "ワンチャン", "ググる"]
FALLBACK_HEDGES = ["かもしれない", "場合によっては", "注意が必要", "補足すると", "一概には"]
FALLBACK_MISTRANSLATION = ["温度 → temperature（サンプリングのパラメータ）"]  # writing-rules.md「## 誤訳の検査」が無いときの予備
OLD_NAMES = ["レックス", "アンドレイ", "架空のキャラクター", "架空の人物"]
AI_HEADER = "#### AIが書きました🤖"
AI_NOTE = "この記事は、AIが書いたものをAIがレビューしてから公開しています。"
# 英語の形容詞・副詞が述語になっている箇所（「interesting です」「robust だ」）。名詞＋です は拾わない
ENGLISH_ADJ = ["interesting", "robust", "obedient", "legit", "scalable", "cool", "nice", "crazy", "tricky", "elegant", "clever", "smart", "huge", "subtle", "weird", "fragile", "brittle", "naive", "safe", "unsafe", "fast", "slow", "cheap", "expensive", "powerful", "impressive", "boring", "exciting", "surprising", "reasonable", "obvious", "hard", "easy", "simple", "complex"]
ENGLISH_PREDICATE_RE = re.compile(r"\b(" + "|".join(ENGLISH_ADJ) + r")\s*(です|でした|ですね|ですよ|だ[。、とねな]|な[のん]?\b|に見え|すぎる|かな)")
# 新しい形は「🟦 **L**：」、旧い形は「**L**:」。全角コロンだけの「**起きたこと**：」は話者ではない
SPEAKER_RE = re.compile(r"^(?:(?P<mark>🟦|🟧)\s*\*\*(?P<new>[^*]+)\*\*[:：]|\*\*(?P<old>[^*]+)\*\*:)\s*(?P<text>.*)$")
SPEAKER_MARK = {"L": "🟦", "A": "🟧"}
VISUAL_FROM = "20270102"  # この日付の slug から、3 行まとめ・話者の色・図を必須にする。前の記事は旧い形のまま検査する
SUMMARY_LABELS = ["**起きたこと**", "**問い**", "**この記事の答え**"]
A_TURN_MAX = 220
MERMAID_MIN, MERMAID_MAX = 1, 3
REFERENCES_MAX = 3  # 掲載項目の外から持ち込む参考記事の上限
MERMAID_CHARS_MAX, MERMAID_AMP_MAX = 2000, 10  # Zenn の上限。超えると図が出ない
LIST_ITEM_RE = re.compile(r"^(?:[-*+]\s+|\d+[.)]\s+)")
URL_RE = re.compile(r"https?://[^\s)>\]」』]+")


def parse_frontmatter(text):
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}, text
    fm_text, body = text[4:end], text[end + 5:]
    fm = {}
    key = None
    for line in fm_text.splitlines():
        m = re.match(r"^([A-Za-z_]+):\s*(.*)$", line)
        if m:
            key, val = m.group(1), m.group(2).strip()
            if val == "":
                fm[key] = []
            else:
                fm[key] = val.strip('"')
        elif key and re.match(r"^\s+-\s+", line):
            fm.setdefault(key, [])
            if isinstance(fm[key], list):
                fm[key].append(line.split("-", 1)[1].strip().strip('"'))
    return fm, body


def read_list_section(path, heading):
    """writing-rules.md の `## <heading>` 節の箇条書きを返す。無ければ None。"""
    if not path or not Path(path).exists():
        return None
    items, inside = [], False
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            inside = line[3:].strip().startswith(heading)
            continue
        if inside and line.startswith("- "):
            items.append(line[2:].strip())
    return items or None


def split_turns(lines):
    """話者ラベル行から次のラベル行の直前までを 1 発言とする。"""
    turns, cur = [], None
    for line in lines:
        m = SPEAKER_RE.match(line)
        if m:
            if cur:
                turns.append(cur)
            cur = {"speaker": m["new"] or m["old"], "mark": m["mark"], "text": m["text"], "lines": [m["text"]]}
        elif cur is not None:
            cur["lines"].append(line)
            cur["text"] += "\n" + line
    if cur:
        turns.append(cur)
    return turns


# 発言の後ろに置く構造ブロック（表・コード・箇条書き・引用・見出し・出典・URL・directive）の行頭
BLOCK_RE = re.compile(r"\s*(\||```|[-*+] |\d+\. |>|#|📎|https?://|:::)")


def repeated_speaker_turns(lines):
    """間に構造ブロックを挟まずに、前と同じ話者が続けた発言の位置（1 始まり）を返す。"""
    kept, in_fence = [], False
    for line in lines:
        fence = line.strip().startswith("```")
        # コード例の中の話者ラベルは発言に数えない
        kept.append("```" if fence or in_fence else line)
        in_fence ^= fence
    turns = split_turns(kept)
    return [n for n, (a, b) in enumerate(zip(turns, turns[1:]), 2)
            if a["speaker"] == b["speaker"] and not any(BLOCK_RE.match(l) for l in a["lines"][1:])]


def unlabeled_dialogue_paragraphs(lines):
    """対話開始後にある、話者ラベルのない本文段落を返す。

    1 ラベル 1 段落を必須とする一方、見出し・表・箇条書き・引用・
    fenced code・directive は直前の発話に属する構造ブロックとして除外する。
    """
    blocks = []
    current = []
    protected = False
    in_fence = False
    in_directive = False

    for line in lines + [""]:
        stripped = line.strip()
        if not stripped and not in_fence and not in_directive:
            if current:
                blocks.append((current, protected))
                current, protected = [], False
            continue

        if stripped.startswith("```"):
            protected = True
            in_fence = not in_fence
        elif re.match(r"^:::[A-Za-z]", stripped):
            protected = True
            in_directive = True
        elif in_directive and stripped == ":::":
            protected = True
            in_directive = False
        elif in_fence or in_directive:
            protected = True
        current.append(line)

    unlabeled = []
    dialogue_started = False
    for block, protected in blocks:
        first = block[0].lstrip()
        if SPEAKER_RE.match(first):
            dialogue_started = True
            continue
        structural = protected or first.startswith(("#", "|", ">", "---", "📎", "@[", "http://", "https://", AI_NOTE)) or bool(LIST_ITEM_RE.match(first))
        if dialogue_started and not structural:
            unlabeled.append("\n".join(block))
    return unlabeled


def spoken(turn):
    """発言の最初の段落（後ろに続く図・表・出典を除いた、話した言葉）を返す。"""
    return "\n".join(turn["lines"]).split("\n\n", 1)[0]


def mermaid_problems(code):
    """Zenn で図が出なくなる書き方を返す。文法の全体は見ない。"""
    problems = []
    if len(code) > MERMAID_CHARS_MAX:
        problems.append(f"{len(code)} chars > {MERMAID_CHARS_MAX}")
    if code.count("&") > MERMAID_AMP_MAX:
        problems.append(f"{code.count('&')} '&' > {MERMAID_AMP_MAX}")
    lines = [l.strip() for l in code.splitlines() if l.strip() and not l.strip().startswith("%%")]
    if not lines or not re.match(r"^flowchart\s+(TD|TB|LR|RL|BT)$", lines[0]):
        problems.append("first line must be 'flowchart TD' or 'flowchart LR'")
    if any(l.count('"') % 2 for l in lines):
        problems.append("unbalanced quotes")
        return problems
    bare = [re.sub(r'"[^"]*"', "", l) for l in lines]
    outside = [l for l in bare if re.search(r"[^\x00-\x7F]", l)]
    if outside:
        problems.append(f"text outside quotes: {outside[:2]}")
    for a, b in ("[]", "{}", "()"):
        if any(l.count(a) != l.count(b) for l in bare):
            problems.append(f"unbalanced {a}{b}")
    if any(re.search(r"(^|[\s>&|])end\s*[\[({]|(-->|---|-\.->|==>|\|)\s*end\b", l) for l in bare):
        problems.append("'end' used as a node id")
    defined = set(re.findall(r"^classDef\s+(\w+)", "\n".join(lines), flags=re.M))
    used = {m.group(1) for l in lines for m in [re.match(r"^class\s+\S+\s+(\w+)", l)] if m}
    used |= set(re.findall(r":::(\w+)", "\n".join(bare)))
    if used - defined:
        problems.append(f"class without classDef: {sorted(used - defined)}")
    return problems


def visual_failures(lines, list_idx, turns):
    """3 行まとめ・話者の色・図の検査。(failures, warnings, stats) を返す。"""
    failures, warnings = [], []
    top = "\n".join(lines[:list_idx] if list_idx is not None else lines).strip()
    m = re.match(r":::message\n(.*?)\n:::(?:\n|$)", top, flags=re.S)
    missing = [w for w in SUMMARY_LABELS if not m or w not in m.group(1)]
    if missing:
        failures.append("FAILURE_SUMMARY_MISSING: the body must open with a :::message block that has " + " ".join(missing))
    unmarked = [t for t in turns if SPEAKER_MARK.get(t["speaker"]) != t["mark"]]
    if unmarked:
        failures.append(f"FAILURE_SPEAKER_COLOR: {len(unmarked)} turn(s) without '🟦 **L**：' / '🟧 **A**：'")
    body = "\n".join(lines)
    diagrams = re.findall(r"^```mermaid[^\n]*\n(.*?)^```", body, flags=re.S | re.M)
    if not MERMAID_MIN <= len(diagrams) <= MERMAID_MAX:
        failures.append(f"FAILURE_MERMAID_COUNT: {len(diagrams)} diagrams, expected {MERMAID_MIN}-{MERMAID_MAX}")
    for n, code in enumerate(diagrams, 1):
        for p in mermaid_problems(code):
            failures.append(f"FAILURE_MERMAID_SYNTAX: diagram {n}: {p}")
    h2 = [i for i, l in enumerate(lines) if l.startswith("## ")]
    if h2 and not re.match(r"\s*:::message", "\n".join(lines[h2[-1] + 1:])):
        failures.append("FAILURE_ANSWER_MISSING: the last '## ' section must open with the answer in a :::message block")
    long_a = [count_chars(spoken(t)) for t in turns if t["speaker"] == "A" and count_chars(spoken(t)) > A_TURN_MAX]
    if long_a:
        warnings.append(f"WARNING_A_TOO_LONG: {len(long_a)} A turn(s) over {A_TURN_MAX} chars (max {max(long_a)})")
    return failures, warnings, {"mermaid": len(diagrams), "A_long_turns": len(long_a)}


def l_titles(text):
    """L の発言に出る『』の作品名の集合を返す。"""
    _, body = parse_frontmatter(text)
    return {t.strip() for turn in split_turns(body.splitlines()) if turn["speaker"] == "L"
            for t in re.findall(r"『([^』\n]+)』", turn["text"])}


def reference_urls(lines, list_urls):
    """本文の参考記事の URL（`📎` の行の次の、URL だけの行。一覧にあるものを除く）を返す。"""
    found, prev = [], ""
    for line in (l.strip() for l in lines):
        if not line:
            continue
        m = re.match(r"^(?:@\[card\]\()?(https?://[^\s)]+)\)?$", line)
        if m and prev.startswith("📎") and m[1] not in list_urls and m[1] not in found:
            found.append(m[1])
        prev = line
    return found


def repeated_references(slug, urls, articles):
    """参考記事のうち、slug より前の対話記事 FILM_LOOKBACK 本にも出るものを {URL: 直近の slug} で返す。"""
    earlier = sorted((p.stem for p in Path(articles).glob("*.md") if p.stem < slug and series.of_slug(p.stem)), reverse=True)
    hits = {}
    for prev in earlier[:FILM_LOOKBACK]:
        seen = set(URL_RE.findall((Path(articles) / f"{prev}.md").read_text(encoding="utf-8")))
        for u in urls:
            if u in seen:
                hits.setdefault(u, prev)
    return hits


def repeated_films(slug, text, articles):
    """L が挙げた作品のうち、slug より前の対話記事 FILM_LOOKBACK 本にも出るものを {作品: 直近の slug} で返す。"""
    titles = l_titles(text)
    if not titles:
        return {}
    earlier = sorted((p.stem for p in Path(articles).glob("*.md") if p.stem < slug and series.of_slug(p.stem)), reverse=True)
    hits = {}
    for prev in earlier[:FILM_LOOKBACK]:
        for t in titles & l_titles((Path(articles) / f"{prev}.md").read_text(encoding="utf-8")):
            hits.setdefault(t, prev)
    return hits


def count_chars(s):
    return len(re.sub(r"\s+", "", s))


def without_code(text):
    """fenced code とインラインコードを除いた本文を返す。"""
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    return re.sub(r"`[^`\n]*`", "", text)


def raw_escape_sequences(text):
    """コード外に残った生の `\\n` / `\\t` を返す。"""
    return re.findall(r"\\[nt]", without_code(text))


def numeric_density_candidates(lines):
    """構造ブロック外で、独立した数値を 3 個以上含む本文文を返す。"""
    prose_lines = []
    in_fence = False
    in_directive = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if re.match(r"^:::[A-Za-z]", stripped):
            in_directive = True
            continue
        if in_directive:
            if stripped == ":::":
                in_directive = False
            continue
        if not stripped or stripped.startswith(("#", "|", ">")) or LIST_ITEM_RE.match(stripped):
            continue
        prose_lines.append(stripped)

    prose = "\n".join(prose_lines)
    prose = re.sub(r"`[^`\n]*`|https?://\S+", "", prose)
    prose = re.sub(r"(?<!\d)\d{4}(?:[-/.年]\d{1,2})(?:[-/.月]\d{1,2}日?)?", "<DATE>", prose)
    prose = re.sub(r"\b([A-Za-z][A-Za-z0-9-]*)\s+\d+(?:\.\d+)+(?!\s*[%％])", r"\1 <VERSION>", prose)
    prose = re.sub(r"\b([A-Z]{2,})\s+\d+(?=\s+[A-Z])", r"\1 <VERSION>", prose)
    number_re = re.compile(
        r"(?<![A-Za-z0-9_.-])(?:"
        r"\d+(?:[.,]\d+)*\s*分の\s*\d+(?:[.,]\d+)*"
        r"|\d+\s*[×xX]\s*\d+"
        r"|\d+(?:[万億兆]\d*)*(?:[.,]\d+)*(?:%|％)?"
        r")(?![A-Za-z0-9_.])"
    )
    candidates = []
    for sentence in re.split(r"(?<=[。！？!?])|\n", prose):
        sentence = sentence.strip()
        if not sentence:
            continue
        values = number_re.findall(sentence)
        if len(values) >= 3:
            candidates.append((len(values), sentence[:160]))
    return candidates


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("slug")
    ap.add_argument("--seen", default=None, help="既読リストのパス（既定はそのシリーズの既読リスト。無ければ URL 照合を警告に格下げ）")
    ap.add_argument("--rules", default=str(DEFAULT_RULES), help="writing-rules.md のパス（無ければ内蔵リスト）")
    ap.add_argument("--json-only", action="store_true")
    args = ap.parse_args()

    run = series.of_slug(args.slug)
    if run is None:
        failure = f"FAILURE_SLUG_FORMAT: slug must be YYYYMMDD-<series>. Known series: {', '.join(series.keys())}"
        print(json.dumps({"pass": False, "skipped": False, "slug": args.slug, "failures": [failure], "warnings": [], "stats": {}},
                         ensure_ascii=False))
        return 1

    path = REPO / "articles" / f"{args.slug}.md"
    if not path.exists():
        print(json.dumps({"pass": False, "skipped": False, "failures": [f"file not found: {path}"], "warnings": [], "stats": {}}, ensure_ascii=False))
        return 2

    text = path.read_text(encoding="utf-8")
    fm, body = parse_frontmatter(text)
    title = fm.get("title", "") if isinstance(fm.get("title"), str) else ""

    failures, warnings, stats = [], [], {}
    banned = read_list_section(args.rules, "禁止語") or FALLBACK_BANNED
    hedges = read_list_section(args.rules, "ヘッジ語") or FALLBACK_HEDGES
    slang = read_list_section(args.rules, "避ける表現") or FALLBACK_SLANG
    if not Path(args.rules).exists():
        warnings.append(f"rules file not found ({args.rules}); using built-in lists")

    # head は slug の日付を含むので、title と slug の日付の食い違いもここで落ちる
    m = re.match("^" + re.escape(run.head) + r": (.+)$", title)
    if not m:
        failures.append(f"FAILURE_TITLE_FORMAT: title must be '{run.head}: <主題>'")
    elif count_chars(m.group(1)) > 20:
        warnings.append("WARNING_TITLE_SUBJECT_LONG: 主題は 20 字以内")
    key = run.series.key
    emoji = fm.get("emoji") if isinstance(fm.get("emoji"), str) else ""
    if not topic_emoji.is_allowed(emoji, key):
        failures.append("FAILURE_FM_EMOJI: emoji must be one of " + " ".join(sorted(topic_emoji.allowed(key)))
                        + "（zenn-style.md の対応表）")
    elif key in topic_emoji.MACHINE_PICKED:
        want = topic_emoji.pick(m.group(1) if m else "", body, key)
        if not topic_emoji.same(emoji, want):
            failures.append(f"FAILURE_FM_EMOJI: {run.series.title} の emoji は主題と本文から選んだ {want}（article-fix.py が書き換える）")
    if fm.get("type") != "tech":
        failures.append("FAILURE_FM_TYPE: type must be tech")
    if str(fm.get("published")).lower() != "false":
        warnings.append("WARNING_FM_PUBLISHED: published is not false (already published?)")
    topics = fm.get("topics") if isinstance(fm.get("topics"), list) else []
    if not topics or len(topics) > 5:
        failures.append("FAILURE_FM_TOPICS: topics must have 1-5 entries")

    lines = body.splitlines()
    # 「## 今日の N 件」は最初の `## ` 見出しにする。一覧節は次の `## ` 見出しまで。本文はその前後
    list_idx = next((i for i, l in enumerate(lines) if re.match(r"^## 今日の\s*\d+\s*件", l)), None)
    if list_idx is None:
        failures.append("FAILURE_LIST_MISSING: '## 今日の N 件' heading not found")
        main_lines, list_lines = lines, []
        declared_n = None
    else:
        list_end = next((i for i in range(list_idx + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
        main_lines, list_lines = lines[:list_idx] + lines[list_end:], lines[list_idx + 1:list_end]
        declared_n = int(re.search(r"(\d+)", lines[list_idx]).group(1))
        first_h2 = next((i for i, l in enumerate(lines) if l.startswith("## ")), None)
        if first_h2 != list_idx:
            failures.append("FAILURE_LIST_POSITION: '## 今日の N 件' must be the first '## ' heading")
    main_text = "\n".join(main_lines)

    if AI_HEADER not in main_text:
        failures.append(f"FAILURE_AI_HEADER: '{AI_HEADER}' missing")
    if AI_NOTE not in main_text:
        failures.append(f"FAILURE_AI_NOTE: '{AI_NOTE}' missing (旧文言「人間が確認してから投稿」は不可)")

    chars_main = count_chars(re.sub(r"```.*?```", "", main_text, flags=re.S))
    stats["chars_main"] = chars_main
    if chars_main < CHARS_MIN or chars_main > CHARS_MAX:
        failures.append(f"FAILURE_LENGTH: main text {chars_main} chars, expected {CHARS_MIN}-{CHARS_MAX}")

    turns = split_turns(main_lines)
    speakers = sorted({t["speaker"] for t in turns})
    bad_speakers = [s for s in speakers if s not in ("L", "A")]
    if bad_speakers:
        failures.append(f"FAILURE_SPEAKER_LABELS: unexpected labels {bad_speakers}")
    unlabeled = unlabeled_dialogue_paragraphs(main_lines)
    stats["unlabeled_dialogue_paragraphs"] = len(unlabeled)
    if unlabeled:
        failures.append(
            "FAILURE_SPEAKER_LABELS: "
            f"{len(unlabeled)} unlabeled dialogue paragraph(s); "
            "every prose paragraph needs **L**: or **A**:"
        )
    if args.slug[:8] >= VISUAL_FROM:
        f, w, s = visual_failures(lines, list_idx, turns)
        failures += f
        warnings += w
        stats.update(s)
    l_turns = [t for t in turns if t["speaker"] == "L"]
    a_turns = [t for t in turns if t["speaker"] == "A"]
    stats["turns_L"], stats["turns_A"] = len(l_turns), len(a_turns)
    repeats = repeated_speaker_turns(main_lines)
    stats["speaker_repeats"] = len(repeats)
    if repeats:
        warnings.append(f"WARNING_SPEAKER_REPEAT: same speaker again with nothing in between, at turn(s) {repeats}")
    if not l_turns or not a_turns:
        failures.append("FAILURE_DIALOGUE_MISSING: need both **L**: and **A**: turns")
    else:
        # L と A の発話数の比較は検査しない（2026-09-13 に条件から外した）
        l_avg = sum(count_chars(spoken(t)) for t in l_turns) / len(l_turns)
        stats["L_avg_chars"] = round(l_avg, 1)
        if l_avg > L_AVG_MAX:
            failures.append(f"FAILURE_L_TOO_LONG: L average {l_avg:.0f} chars > {L_AVG_MAX}")
    for name in OLD_NAMES:
        if name in main_text:
            failures.append(f"FAILURE_OLD_NAME: '{name}' found")

    h2 = [l for l in main_lines if l.startswith("## ")]
    deeper = [l for l in main_lines if re.match(r"^#{3,}\s", l) and not l.startswith(AI_HEADER)]
    stats["h2"] = len(h2)
    if not (H2_MIN <= len(h2) <= H2_MAX):
        failures.append(f"FAILURE_H2_COUNT: {len(h2)} '## ' headings in main text, expected {H2_MIN}-{H2_MAX}")
    if deeper:
        failures.append(f"FAILURE_HEADING_DEPTH: headings deeper than ## found ({len(deeper)})")

    fences = [l for l in lines if l.strip().startswith("```")]
    if len(fences) % 2:
        failures.append("FAILURE_CODE_FENCE: unbalanced ``` fences")
    for l in fences:
        if l.strip() == "```" and fences.index(l) % 2 == 0:
            warnings.append("WARNING_CODE_LANG: code fence without language")
            break
    block, table_issues = [], 0
    for l in main_lines + [""]:
        if l.strip().startswith("|"):
            block.append(l)
        else:
            if len(block) >= 2:
                cols = {l.strip().strip("|").count("|") for l in block}
                if len(cols) > 1:
                    table_issues += 1
            block = []
    if table_issues:
        failures.append(f"FAILURE_TABLE_COLUMNS: {table_issues} table(s) with uneven columns")

    # --- raw escape sequences（コード例以外の `\\n` / `\\t` は段落や字下げの破損）
    raw_escapes = raw_escape_sequences(body)
    stats["raw_escapes"] = len(raw_escapes)
    if raw_escapes:
        failures.append(f"FAILURE_RAW_ESCAPE: {len(raw_escapes)} raw escape sequence(s)")

    # --- numeric density（比較かどうかの最終判断は style reviewer に残す）
    numeric_dense = numeric_density_candidates(main_lines)
    stats["numeric_density"] = len(numeric_dense)
    for count, excerpt in numeric_dense:
        warnings.append(f"WARNING_NUMERIC_DENSITY: {count} values in prose sentence: {excerpt}")

    # --- banned words（禁止語は failure。動詞「効く」の活用形もここに含まれる）
    for w in banned:
        if w in body:
            failures.append(f"FAILURE_BANNED_WORD: '{w}' x{body.count(w)}")

    # --- English adjectives used as predicates（warning。style reviewer が Must fix として扱う）
    eng_hits = [m.group(0) for m in ENGLISH_PREDICATE_RE.finditer(main_text)]
    stats["english_predicates"] = len(eng_hits)
    if eng_hits:
        warnings.append(f"WARNING_ENGLISH_PREDICATE: {len(eng_hits)} hit(s): {eng_hits[:3]}")

    # --- engineer-blog slang（避ける表現は warning。style reviewer が Must fix として扱う）
    slang_hits = {}
    for w in slang:
        if w == "秒で":
            # 「10秒で処理」のような所要時間の表現は俗語ではない。数字の直後は除外する
            n = len([m for m in re.finditer(re.escape(w), main_text) if not (m.start() > 0 and main_text[m.start() - 1].isdigit())])
        else:
            n = main_text.count(w)
        if n:
            slang_hits[w] = n
    stats["slang"] = sum(slang_hits.values())
    for w, n in slang_hits.items():
        warnings.append(f"WARNING_BLOG_SLANG: '{w}' x{n}")

    # --- English nouns（方針: 一般名詞は原則すべて日本語。小文字始まりの英単語・英語句が本文に残っていれば warning。
    #     style reviewer が Must fix に格上げし、writer が文脈で訳す。固有名詞（大文字始まり）と「英語のままにする語」は除く）
    keep_words = {w.lower() for w in (read_list_section(args.rules, "英語のままにする語") or [])}
    prose = re.sub(r"```.*?```", "", main_text, flags=re.S)
    prose = "\n".join(l for l in prose.splitlines() if not l.startswith(">"))
    prose = re.sub(r"`[^`\n]*`|https?://\S+", "", prose)
    en_hits = {}
    for m in re.finditer(r"(?<![A-Za-z0-9_\-])[a-z][a-z0-9\-]*(?: [a-z][a-z0-9\-]*)*(?![A-Za-z0-9_\-])", prose):
        phrase = m.group(0)
        words = [w for w in phrase.split(" ") if w.lower() not in keep_words]
        if not words:
            continue
        phrase = " ".join(words)
        en_hits[phrase] = en_hits.get(phrase, 0) + 1
    stats["glossary"] = sum(en_hits.values())  # 旧 WARNING_GLOSSARY の後継。名前は run-log の互換のため残す
    stats["english_nouns"] = stats["glossary"]
    if en_hits:
        top = sorted(en_hits.items(), key=lambda kv: -kv[1])
        warnings.append("WARNING_ENGLISH_NOUN: " + ", ".join(f"'{w}' x{n}" for w, n in top[:40]))

    # --- mistranslation（英語の専門用語を字面どおり訳した語: 温度 → temperature。writing-rules「誤訳の検査」節の日本語側が本文にあれば warning。
    #     style reviewer が文脈を見て Must fix に格上げし、writer が英語に戻す。物理的な温度の話は例外なので failure にはしない）
    mis_items = read_list_section(args.rules, "誤訳の検査") or FALLBACK_MISTRANSLATION
    mis_hits = []
    for item in mis_items:
        if "→" not in item:
            continue
        ja, en = (x.strip() for x in item.split("→", 1))
        en = re.sub(r"[（(].*$", "", en).strip()
        n = prose.count(ja)
        if n:
            mis_hits.append((ja, en, n))
    stats["mistranslation"] = sum(n for _, _, n in mis_hits)
    for ja, en, n in mis_hits:
        warnings.append(f"WARNING_MISTRANSLATION: '{ja}' x{n} → '{en}' のまま書く")

    # --- glued translation（辞書の訳語と英小文字語が空白なしで隣接: 道具call、codingエージェント、モデルtraining。
    #     置換の副作用で生じる形なので failure。大文字始まり（モデルID）は固有名詞として除外）
    ja_terms = sorted({i.split("→", 1)[1].strip() for i in (read_list_section(args.rules, "定訳（") or []) if "→" in i}, key=len, reverse=True)
    ja_terms = [t for t in ja_terms if t and not re.search(r"[A-Za-z]", t)]
    glued = {}
    if ja_terms:
        alt = "|".join(re.escape(t) for t in ja_terms)
        for m in re.finditer(r"(?:" + alt + r")[a-z][a-z0-9\-]*|(?<![A-Za-z0-9\-])[a-z][a-z0-9\-]*(?:" + alt + r")", prose):
            glued[m.group(0)] = glued.get(m.group(0), 0) + 1
    stats["glued"] = sum(glued.values())
    if glued:
        failures.append("FAILURE_GLUED_TRANSLATION: " + ", ".join(f"'{w}' x{n}" for w, n in sorted(glued.items(), key=lambda kv: -kv[1])[:20]))

    # --- stock phrases（決まり文句が 1 記事に 2 回以上。warning。style reviewer が Must fix に格上げする）
    stock = read_list_section(args.rules, "決まり文句") or []
    stock_hits = {w: main_text.count(w) for w in stock if main_text.count(w) >= 2}
    stats["stock_phrases_repeated"] = len(stock_hits)
    for w, n in stock_hits.items():
        warnings.append(f"WARNING_STOCK_PHRASE: '{w}' x{n}")

    # --- repeated films（L の映画が直近の記事と同じ。warning。style reviewer が Must fix に格上げする）
    films = repeated_films(args.slug, text, path.parent)
    stats["films_repeated"] = len(films)
    for t, prev in sorted(films.items()):
        warnings.append(f"WARNING_FILM_REPEAT: 『{t}』 は {prev} にも出ている")

    hedge_count = sum(main_text.count(h) for h in hedges)
    per_1000 = hedge_count * 1000 / max(chars_main, 1)
    stats["hedges"], stats["hedges_per_1000"] = hedge_count, round(per_1000, 2)
    if per_1000 > HEDGE_PER_1000_MAX:
        failures.append(f"FAILURE_HEDGE_PILEUP: {hedge_count} hedge phrases ({per_1000:.1f}/1000 chars) > {HEDGE_PER_1000_MAX}")
    a_numbered = 0
    for t in a_turns:
        if sum(1 for l in t["lines"] if re.match(r"^\s*\d+\.\s+", l)) >= 2:
            a_numbered += 1
    stats["A_numbered_lists"] = a_numbered
    if a_numbered > A_NUMBERED_LISTS_MAX:
        failures.append(f"FAILURE_A_NUMBERED_LISTS: {a_numbered} A turns use numbered lists (max {A_NUMBERED_LISTS_MAX})")

    # --- 冒頭一覧 vs seen file, and URLs in main text
    list_urls = URL_RE.findall("\n".join(list_lines))
    list_items = [l for l in list_lines if re.match(r"^\s*\d+\.\s+", l)]
    stats["list_items"], stats["list_urls"] = len(list_items), len(list_urls)
    if declared_n is not None:
        if len(list_items) != declared_n:
            failures.append(f"FAILURE_LIST_COUNT: heading says {declared_n} but {len(list_items)} numbered items")
        if len(list_urls) < len(list_items):
            failures.append(f"FAILURE_LIST_URLS: {len(list_items)} items but {len(list_urls)} URLs")
    seen_path = Path(args.seen) if args.seen else run.seen
    if seen_path.exists():
        try:
            seen = json.loads(seen_path.read_text(encoding="utf-8"))
            # seen は日付なしの累積配列（過去の巡回分をすべて含む）なので、
            # 「既読が一覧に無い」は失敗にできない。一覧側の URL が既読に無い場合だけ知らせる
            extra = [u for u in list_urls if u not in seen]
            stats["list_urls_not_in_seen"] = len(extra)
            if extra:
                warnings.append(f"WARNING_LIST_VS_SEEN_EXTRA: {len(extra)} list URL(s) not in seen file: {extra[:3]}")
        except Exception as e:
            warnings.append(f"WARNING_SEEN_UNREADABLE: {e}")
    else:
        warnings.append("WARNING_SEEN_MISSING: seen file not found; skipped list/seen comparison")
    main_urls = URL_RE.findall(main_text)
    refs = []
    if args.slug[:8] >= VISUAL_FROM:
        refs = reference_urls(main_lines, list_urls)
        stats["references"] = len(refs)
        if not refs:
            warnings.append("WARNING_REFERENCE_MISSING: 掲載項目の外から持ち込んだ参考記事（📎 の行と URL）が無い")
        elif len(refs) > REFERENCES_MAX:
            failures.append(f"FAILURE_REFERENCE_COUNT: {len(refs)} reference URL(s), max {REFERENCES_MAX}")
        for u, prev in repeated_references(args.slug, refs, path.parent).items():
            warnings.append(f"WARNING_REFERENCE_REPEAT: {u} は {prev} にも出ている")
    stray = sorted({u for u in main_urls if u not in list_urls and u not in refs})
    if stray:
        failures.append(f"FAILURE_STRAY_URL: {len(stray)} URL(s) in main text that are neither in the list section nor a 📎 reference: {stray[:3]}")

    ok = not failures
    result = {"pass": ok, "skipped": False, "slug": args.slug, "failures": failures, "warnings": warnings, "stats": stats}
    if not args.json_only:
        print(f"{'PASS' if ok else 'FAIL'}  {args.slug}  chars={chars_main} L={stats.get('turns_L')} A={stats.get('turns_A')} h2={stats.get('h2')} hedges={hedge_count}")
        for f in failures:
            print(f"  ✗ {f}")
        for w in warnings:
            print(f"  ! {w}")
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
