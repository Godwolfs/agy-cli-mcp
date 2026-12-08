"""Conversation tools against a synthetic copy of agy's conversation index."""

import json
import os
import sqlite3
from pathlib import Path

from agy_cli_mcp import server

C1 = "aaaaaaaa-1111-2222-3333-444444444444"
C2 = "bbbbbbbb-1111-2222-3333-444444444444"


def _offsets(*parts):
    """[[step, byte_offset], ...] for messages joined with newlines."""
    out, pos = [], 0
    for step, text in parts:
        out.append([step, pos])
        pos += len((text + "\n").encode("utf-8"))
    return json.dumps(out).encode()


def _build_index():
    path = Path(os.environ["AGY_DATA_DIR"]) / "conversation_summaries.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE conversation_summaries (conversation_id text PRIMARY KEY, title text, preview text, "
                "step_count integer, last_modified_time datetime, workspace_uris text, status text, "
                "project_id text, agent_name text, parent_conversation_id text, raw_summary blob)")
    con.execute("CREATE VIRTUAL TABLE conversations_fts USING fts5(conversation_id UNINDEXED, chunk_index UNINDEXED, "
                "user_step_byte_offsets UNINDEXED, agent_step_byte_offsets UNINDEXED, title, workspace, project, "
                "user_body, agent_body)")
    con.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (C1, "", "Fix the login bug", 6, "2026-01-02 10:00:00", '["file:///w/app"]',
                 "CASCADE_RUN_STATUS_IDLE", "p", "", "", b"x"))
    con.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (C2, "", "写一个排序函数", 3, "2026-01-03 10:00:00", '["file:///w/lib"]',
                 "CASCADE_RUN_STATUS_IDLE", "p", "", "", b"x"))
    users = [(0, "Fix the login bug"), (4, "Also add a test")]
    agents = [(1, "Looking at auth.py."), (3, "Fixed the token check."), (5, "Test added.")]
    con.execute("INSERT INTO conversations_fts VALUES (?,?,?,?,?,?,?,?,?)",
                (C1, -1, "", "", "Fix the login bug", "app", "p", "", ""))
    con.execute("INSERT INTO conversations_fts VALUES (?,?,?,?,?,?,?,?,?)",
                (C1, 0, _offsets(*users), _offsets(*agents), "", "", "",
                 "\n".join(t for _, t in users) + "\n", "\n".join(t for _, t in agents) + "\n"))
    con.execute("INSERT INTO conversations_fts VALUES (?,?,?,?,?,?,?,?,?)",
                (C2, 0, _offsets((0, "写一个排序函数")), _offsets((1, "好的，这是快速排序。")), "", "", "",
                 "写一个排序函数\n", "好的，这是快速排序。\n"))
    con.commit()
    con.close()


def test_missing_index():
    res = server.agy_conversation_info(C1)
    assert res["success"] is False and "AGY_DATA_DIR" in res["error"]


def test_info_by_prefix():
    _build_index()
    res = server.agy_conversation_info("aaaaaaaa")
    assert res["success"] and res["conversation_id"] == C1 and res["workspaces"] == ["file:///w/app"]
    assert "raw_summary" not in res
    assert server.agy_conversation_info("x' OR 1=1 --")["success"] is False


def test_unknown_prefix():
    _build_index()
    res = server.agy_conversation_info("cccc")
    assert res["success"] is False and "unknown conversation" in res["error"]


def test_messages_in_step_order():
    _build_index()
    res = server.agy_conversation_messages(C1, limit=0)
    assert [(m["step"], m["role"], m["text"]) for m in res["messages"]] == [
        (0, "user", "Fix the login bug"), (1, "agent", "Looking at auth.py."), (3, "agent", "Fixed the token check."),
        (4, "user", "Also add a test"), (5, "agent", "Test added.")]
    assert [m["step"] for m in server.agy_conversation_messages(C1, limit=2)["messages"]] == [4, 5]
    assert server.agy_conversation_messages(C1, role="user", limit=0)["total"] == 2
    short = server.agy_conversation_messages(C1, max_chars=4, limit=1)["messages"][0]["text"]
    assert short.startswith("Test") and short.endswith("(truncated)")
    assert server.agy_conversation_messages(C2)["messages"][1]["text"] == "好的，这是快速排序。"


def test_search():
    _build_index()
    res = server.agy_conversations_search("TOKEN check")
    assert res["total"] == 1 and res["conversations"][0]["conversation_id"] == C1
    assert res["conversations"][0]["matched_in"] == "agent_body"
    assert server.agy_conversations_search("快速排序")["conversations"][0]["conversation_id"] == C2
    assert server.agy_conversations_search("100%")["total"] == 0  # LIKE wildcards are escaped
    assert server.agy_conversations_search("bug", workspace="lib")["total"] == 0
    assert server.agy_conversations_search("  ")["success"] is False
