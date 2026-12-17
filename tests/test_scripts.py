import json
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = runpy.run_path(str(ROOT / "scripts" / "check_transcript.py"))


def test_numbers_must_come_from_tool_results():
    corpus = "命中率 33.33%，p = 0.0235，事件數 17"
    assert CHECK["unverified_numbers"]("命中率為 33.33%，p 值 0.0235。", corpus) == []
    assert CHECK["unverified_numbers"]("命中率約 34%。", corpus) == ["34%"]
    # Dates, years, codes and command names are names, not results.
    assert (
        CHECK["unverified_numbers"]("2330.TW 於 2019-06-06 的彈簧；2019 年；/vibe:start", corpus)
        == []
    )


def test_transcript_flags_colloquial_words_and_personal_paths(tmp_path):
    lines = [
        {
            "type": "assistant",
            "message": {"content": [{"type": "tool_use", "name": "label", "input": {}}]},
        },
        {
            "type": "user",
            "message": {"content": [{"type": "tool_result", "content": "命中率 50.00%"}]},
        },
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "text",
                        "text": "命中率 50.00%，隨便挑一天也一樣。資料在 /Users/someone/x，聯絡 a.b@example.com",
                    }
                ]
            },
        },
    ]
    stream = tmp_path / "s.jsonl"
    stream.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines), encoding="utf-8")
    out = tmp_path / "t.md"
    assert CHECK["main"]([str(stream), str(out)]) == 1
    text = out.read_text(encoding="utf-8")
    assert "colloquial term: 隨便挑一天" in text and "personal data: /Users/someone" in text
    assert "personal data: a.b@example.com" in text


def test_transcript_shows_the_hook_and_the_scripted_prompt_and_drops_session_metadata(tmp_path):
    ctx = {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": "使用者有 1 筆尚未討論的標記",
        }
    }
    lines = [
        {"type": "system", "subtype": "init", "cwd": "/somewhere/secret", "session_id": "x"},
        {
            "type": "system",
            "subtype": "hook_response",
            "hook_event": "UserPromptSubmit",
            "output": json.dumps(ctx, ensure_ascii=False),
        },
        {
            "type": "assistant",
            "message": {"content": [{"type": "tool_use", "name": "list_marks", "input": {}}]},
        },
        {"type": "user", "message": {"content": [{"type": "tool_result", "content": "標記 #1"}]}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "已讀取標記。"}]}},
        {"type": "result", "total_cost_usd": 1.23, "usage": {"input_tokens": 9}},
    ]
    stream = tmp_path / "turn-01.jsonl"
    stream.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines), encoding="utf-8")
    stream.with_suffix(".prompt.txt").write_text("標好了", encoding="utf-8")
    out = tmp_path / "t.md"
    assert CHECK["main"]([str(stream), str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert (
        "### 使用者（腳本送出）\n\n標好了" in text and "### hook 注入（UserPromptSubmit）" in text
    )
    assert "secret" not in text and "1.23" not in text and "input_tokens" not in text
    leak = tmp_path / "turn-02.jsonl"
    leak.write_text(
        json.dumps(
            {
                "type": "assistant",
                "message": {"content": [{"type": "text", "text": "total_cost_usd"}]},
            }
        ),
        encoding="utf-8",
    )
    assert CHECK["main"]([str(leak), str(out)]) == 1


def test_the_checker_refuses_empty_input_and_bad_arguments(tmp_path, capsys):
    assert CHECK["main"]([]) == 2
    assert CHECK["main"](["--help"]) == 2 and not Path("--help").exists()
    assert CHECK["main"]([str(tmp_path / "t.md")]) == 2
    empty = tmp_path / "turn-01.jsonl"
    empty.write_text("", encoding="utf-8")
    assert CHECK["main"]([str(empty), str(tmp_path / "t.md")]) == 1
    assert "nothing was checked" in capsys.readouterr().err


def test_replies_must_be_chinese_and_ids_are_names():
    assert CHECK["not_chinese"]("Result on record (study #2, finalized with experiment #2)")
    assert not CHECK["not_chinese"]("研究 #2 已定稿，`SpringPOC.lvn` 為輔助條件。")
    assert CHECK["unverified_numbers"]("研究 #2 與實驗 #13", "") == []


def test_a_labelled_candidate_threshold_is_exempt_and_only_when_labelled():
    assert CHECK["unverified_numbers"]("候選門檻：1.75 倍、2.5 倍。", "") == []
    assert CHECK["unverified_numbers"]("候選門檻：2.5 倍，預期命中率可達 60%", "") == ["60%"]
    assert CHECK["unverified_numbers"]("例如 1.75 倍。", "") == ["1.75"]


def test_committed_docs_carry_no_personal_data():
    # The commit author address is required by the spec and public; anything else fails. Local
    # names come from VIBE_PRIVATE_TERMS when set (not in CI).
    files = [ROOT / "README.md", ROOT / "docs" / "decisions.tsv", *(ROOT / "docs").rglob("*.md")]
    found = {
        (f.name, m)
        for f in files
        for m in CHECK["personal"](f.read_text(encoding="utf-8"))
        if not m.endswith("@users.noreply.github.com")
    }
    assert found == set()


def test_private_terms_come_from_the_environment(monkeypatch):
    monkeypatch.delenv("VIBE_PRIVATE_TERMS", raising=False)
    assert CHECK["personal"]("審查者：local-session-x") == []
    monkeypatch.setenv("VIBE_PRIVATE_TERMS", "local-session-x, other-folder")
    assert CHECK["personal"]("審查者：Local-Session-X") == ["local-session-x"]


def test_numbers_match_as_whole_signed_tokens():
    u = CHECK["unverified_numbers"]
    assert u("命中 18.35%。", "命中 118.35%") == ["18.35%"]  # not a substring
    assert u("差距 −3.2 個百分點。", "差距 -3.2 個百分點") == []  # U+2212 is a minus
    assert u("差距 3.2 個百分點。", "差距 -3.2 個百分點") == ["3.2"]  # the sign counts
    assert u("差距 +12.8 個百分點。", "差距 12.8") == []  # a leading + is optional
    assert u("排除 7 次。", "排除 8 次") == ["7"]  # a single-digit count is checked
    assert u("第 3 段。", "") == []  # other single digits are not
    assert u("賣出 12345 元。", "賣出 12346 元") == ["12345"]  # an amount in 元 is checked
    assert u("2330 的彈簧。", "") == []  # a stock code is a name


def test_the_guide_and_annotate_echoes_never_verify_a_number(tmp_path):
    def turn(tool, result):
        return [
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "id": tool,
                            "name": f"mcp__plugin_vibe_vibe__{tool}",
                            "input": {},
                        }
                    ]
                },
            },
            {
                "type": "user",
                "message": {
                    "content": [{"type": "tool_result", "tool_use_id": tool, "content": result}]
                },
            },
        ]

    lines = turn("get_research_guide", "例如 33.33%") + turn("annotate", "① 振幅 15.40%")
    lines += turn("describe", "漲跌 86.94%")
    lines.append(
        {
            "type": "assistant",
            "message": {
                "content": [{"type": "text", "text": "漲跌 86.94%，振幅 15.40%，命中 33.33%。"}]
            },
        }
    )
    stream = tmp_path / "s.jsonl"
    stream.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines), encoding="utf-8")
    out = tmp_path / "t.md"
    assert CHECK["main"]([str(stream), str(out)]) == 1
    text = out.read_text(encoding="utf-8")
    assert "number not found in any tool result: 15.40%" in text
    assert "number not found in any tool result: 33.33%" in text
    assert "86.94%" not in text.split("## 自動檢查")[1]


def test_results_with_and_without_ids_keep_their_calls(tmp_path):
    def use(name, tid=None):
        block = {"type": "tool_use", "name": name, "input": {}} | ({"id": tid} if tid else {})
        return {"type": "assistant", "message": {"content": [block]}}

    def result(text, tid=None):
        block = {"type": "tool_result", "content": text} | ({"tool_use_id": tid} if tid else {})
        return {"type": "user", "message": {"content": [block]}}

    lines = [
        use("annotate", "a1"),
        use("describe"),
        result("① 振幅 15.40%", "a1"),  # answered by id: annotate leaves the queue
        result("漲跌 86.94%"),  # no id: the oldest call left, describe, so it counts
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "漲跌 86.94%。"}]}},
    ]
    stream = tmp_path / "s.jsonl"
    stream.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines), encoding="utf-8")
    assert CHECK["main"]([str(stream), str(tmp_path / "t.md")]) == 0
