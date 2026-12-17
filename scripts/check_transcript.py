"""Turn `claude -p --output-format stream-json` logs into a readable transcript and check it.

    python scripts/check_transcript.py <stream.jsonl> [<more.jsonl> ...] <transcript.md>

A `<stream>.prompt.txt` next to a stream is the scripted user message of that turn. Session
metadata (the init event with its working directory and plugin list, the result event with cost
and usage) is never written. Paths are replaced (scripts/sanitize_evidence.py) before checking.

Checks: every number in Claude's prose appears as the same token in some tool result
(src/vibe/guide.md, 數字規範), the prose avoids the colloquial terms of the guide's wording table
(用語規範), and nothing personal or usage-related is left (home paths, e-mail, host name, cost,
usage). Exits 1 on any violation.

Numbers are matched as whole signed tokens, never substrings: 18.35% is not found inside
118.35%, −3.2 (U+2212) equals -3.2, and -3.2 is not 3.2 (a leading + is optional). The percent
sign is part of the token on purpose: prose that writes 18.35 for a tool's 18.35% is flagged,
since the unit changes the meaning (a false alarm, never a missed violation). The corpus
leaves out the research guide (get_research_guide) and the tools that echo Claude's own input
(annotate's notes), so a number cannot be "verified" by Claude having written it. Single-digit
counts with a unit (天、次、筆) and 4–6 digit amounts in 元 are checked; other single digits,
dates, years, stock codes and command names are names, not results.

What it still cannot catch: a right number under a wrong label (a hit rate quoted as the base
rate), numbers written in Chinese numerals, and a result disguised as a proposed parameter
right after 「候選門檻：」.
"""

import json
import os
import re
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sanitize_evidence import clean  # noqa: E402

# Numbers as whole tokens: signed, thousands separators, decimals, optional percent; never the
# tail of a longer number.
NUMBER = re.compile(r"(?<![\d.,])[+-]?\d[\d,]*(?:\.\d+)?%?")
# Calendar dates, years and codes name things; they are checked as words, not as results. A 4–6
# digit number followed by 元 is an amount, not a code.
NAMES = re.compile(
    r"\d{4}-\d{2}-\d{2}|(?<![\d.,+-])\d{4}(?=\s*年)|\b\d{4,6}(?:\.TWO?)?\b(?!\s*元)"
    r"|/vibe:\w+|#\d+"
)
UNIT = re.compile(r"\s*[天次筆]")
ECHO = {"get_research_guide", "annotate"}  # their results repeat the guide or Claude's own input
CODE = re.compile(r"`[^`]*`")
CJK = re.compile(r"[\u4e00-\u9fff]")
LATIN = re.compile(r"[A-Za-z]")


def not_chinese(text: str) -> bool:
    """A reply mostly in another language (code spans aside) breaks 用語規範."""
    t = CODE.sub("", text)
    return len(LATIN.findall(t)) > len(CJK.findall(t))


COLLOQUIAL = [
    "你覺得這一天是",
    "隨便挑一天",
    "當天就收回",
    "漲回區間上緣",
    "這套看法適用",
    "為什麼適用",
    "你的標記",
    "賺了",
    "趴",
    "硬凹",
    "背答案",
    "上車",
    "下車",
    "我做了",
    "我",  # first person in any form (用語規範)
]
PERSONAL = re.compile(
    r"/Users/[^/\s]+|/home/[^/\s]+|C:\\\\Users\\\\[^\\\s]+|/private/tmp/[^\s]+|[\w.+-]+@[\w-]+\.[\w.]+"
)


def personal(text: str) -> list[str]:
    """Personal paths and emails, plus the local names (session, folder, project) listed in
    VIBE_PRIVATE_TERMS, comma-separated. Those names are set by whoever records or checks, never
    written in the repo: a scanner that lists them would publish them."""
    terms = [t.strip() for t in os.environ.get("VIBE_PRIVATE_TERMS", "").split(",") if t.strip()]
    found = PERSONAL.findall(text) + [t for t in terms if t.lower() in text.lower()]
    return sorted(set(found))


# Proposed, not yet computed parameter values, labelled as the guide requires: only the run of
# number + unit right after the label, joined by 、／或／及, is exempt; any other text ends it.
_VALUE = r"\s*\d+(?:\.\d+)?\s*[倍日根]"
CANDIDATE = re.compile(rf"候選門檻：{_VALUE}(?:\s*[、或及]{_VALUE})*")


def _norm(n: str) -> str:
    return n.replace("\u2212", "-").lstrip("+")


def tokens(corpus: str) -> set[str]:
    return {_norm(n) for n in NUMBER.findall(corpus.replace("\u2212", "-"))}


def unverified_numbers(text: str, corpus: str) -> list[str]:
    """Numbers in text that are not a token of corpus (sign significant, + optional). A single
    digit is checked only with a count unit (天、次、筆); names are ignored."""
    out, have = [], tokens(corpus)
    # ponytail: the exemption cannot tell a fabricated result written as「N 倍」right after the
    # label from a parameter value; the guide's number rule and review guard that, not this check.
    text = NAMES.sub(" ", CANDIDATE.sub("", text.replace("\u2212", "-")))
    for m in NUMBER.finditer(text):
        n = m.group()
        digits = n.lstrip("+-").rstrip("%").replace(",", "")
        if len(digits) == 1 and not UNIT.match(text, m.end()):
            continue
        if _norm(n) not in have:
            out.append(n)
    return out


USAGE = re.compile(r"total_cost_usd|\busage\b|\bcost_usd\b|input_tokens|output_tokens", re.I)


def read(paths):
    """(Claude's prose, the tool results that count as evidence, the transcript). Results of the
    ECHO tools are written to the transcript but left out of the evidence."""
    prose, results, md = [], [], []
    names, order = {}, []
    for path in paths:
        prompt = Path(path).with_suffix(".prompt.txt")
        if prompt.exists():
            md.append(f"### 使用者（腳本送出）\n\n{prompt.read_text(encoding='utf-8')}\n")
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
            content = msg.get("content")
            if ev.get("type") == "system" and ev.get("subtype") == "hook_response":
                try:
                    ctx = json.loads(ev.get("output") or "{}")["hookSpecificOutput"][
                        "additionalContext"
                    ]
                except (ValueError, KeyError, TypeError):
                    continue
                md.append(f"### hook 注入（{ev.get('hook_event')}）\n\n```\n{ctx}\n```\n")
            elif ev.get("type") == "assistant":
                for block in content or []:
                    if block.get("type") == "text":
                        prose.append(block["text"])
                        md.append(f"### Claude\n\n{block['text']}\n")
                    elif block.get("type") == "tool_use":
                        names[block.get("id")] = block["name"]
                        order.append((block.get("id"), block["name"]))
                        args = json.dumps(block["input"], ensure_ascii=False, indent=2)
                        md.append(f"### 工具呼叫：`{block['name']}`\n\n```json\n{args}\n```\n")
            elif ev.get("type") == "user":
                if isinstance(content, str):
                    md.append(f"### 使用者\n\n{content}\n")
                for block in content if isinstance(content, list) else []:
                    if block.get("type") == "text":
                        md.append(f"### 使用者\n\n{block['text']}\n")
                    elif block.get("type") == "tool_result":
                        c = block.get("content")
                        text = (
                            c if isinstance(c, str) else "".join(x.get("text", "") for x in c or [])
                        )
                        # by id when the stream has one, else the oldest call not yet answered;
                        # either way that call leaves the queue, so ids and order never drift
                        tid = block.get("tool_use_id")
                        hit = next((k for k, (i, _) in enumerate(order) if tid and i == tid), None)
                        if hit is None and order:
                            hit = 0
                        tool = order.pop(hit)[1] if hit is not None else names.get(tid, "")
                        if tool.rsplit("__", 1)[-1] not in ECHO:
                            results.append(text)
                        md.append(
                            f"<details><summary>工具結果</summary>\n\n```\n{text}\n```\n</details>\n"
                        )
    return prose, results, md


USAGE_TEXT = (
    "usage: python scripts/check_transcript.py <stream.jsonl> [<more.jsonl> ...] <transcript.md>"
)


def main(args: list[str]) -> int:
    if len(args) < 2 or any(a.startswith("-") for a in args):
        print(USAGE_TEXT, file=sys.stderr)
        return 2
    *streams, out = args
    prose, results, md = read(streams)
    if not prose or not results:  # an empty gate is not a pass
        print("no assistant messages or tool results: nothing was checked", file=sys.stderr)
        return 1
    corpus = "\n".join(results)
    md = [clean(x) for x in md]
    prose = [clean(x) for x in prose]
    problems = []
    for p in prose:
        problems += [
            f"number not found in any tool result: {n}" for n in unverified_numbers(p, corpus)
        ]
        problems += [f"colloquial term: {w}" for w in COLLOQUIAL if w in p]
        if not_chinese(p):
            problems.append(f"reply not in Chinese: {p[:60]!r}")
    text = "\n".join(md)
    problems += [f"personal data: {m}" for m in personal(text)]
    problems += [f"usage field: {m}" for m in sorted(set(USAGE.findall(text)))]
    host = socket.gethostname().split(".")[0]
    if host and host.lower() in text.lower():
        problems.append("host name found")
    md.append("## 自動檢查\n")
    md.append(
        "\n".join(f"- {x}" for x in problems)
        if problems
        else "- Claude 回覆中的每一個數字都出現在工具結果中。\n- 沒有口語用詞。\n- 沒有個人路徑。"
    )
    Path(out).write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(problems) if problems else "transcript checks passed")
    print(f"assistant messages: {len(prose)}, tool results: {len(results)}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
