"""A stand-in for the agy CLI, used by the test suite (AGY_BIN points here).

Agent runs (`--print=<prompt> --output-format stream-json`) behave according to the prompt:
  FAIL     -> result with status ERROR
  ERREVENT -> an "error" event before a successful result
  LINGER   -> prints the result, then sleeps instead of exiting
  SLEEP    -> sleeps 30 s before answering
  anything else -> answers "echo: <prompt>"
Every invocation writes its arguments to argv.json in the current directory.
Subcommands print canned output modelled on agy 1.5.x.
"""

import json
import sys
import time
from pathlib import Path

CONV = "00000000-0000-0000-0000-0000000000aa"


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def flag(argv, name):
    for a in argv:
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return None


def run(argv):
    prompt = flag(argv, "--print")
    cid = flag(argv, "--conversation") or CONV
    emit({"event": "init", "conversation_id": cid, "init": {"model": flag(argv, "--model") or "fake-model",
                                                             "tools": ["read_file", "run_command"]}})
    emit({"event": "step_update", "step_update": {"conversation_id": cid, "step_index": 0, "state": "DONE",
                                                  "step_type": "user_input"}})
    if "SLEEP" in prompt:
        time.sleep(30)
    emit({"event": "step_update", "step_update": {"conversation_id": cid, "step_index": 1, "state": "ACTIVE",
                                                  "step_type": "tool", "tool_name": "read_file"}})
    emit({"event": "step_update", "step_update": {"conversation_id": cid, "step_index": 1, "state": "DONE",
                                                  "step_type": "tool", "tool_name": "read_file",
                                                  "duration_seconds": 0.1}})
    emit({"event": "step_update", "step_update": {"conversation_id": cid, "step_index": 2, "state": "DONE",
                                                  "step_type": "agent_response", "text_delta": "ok"}})
    if "ERREVENT" in prompt:
        emit({"event": "error", "error": {"message": "transient"}})
    if "FAIL" in prompt:
        emit({"event": "result", "result": {"conversation_id": cid, "status": "ERROR", "error": "boom"}})
        print("something went wrong", file=sys.stderr)
        return 1
    result = {"conversation_id": cid, "status": "SUCCESS", "response": f"echo: {prompt}",
              "duration_seconds": 0.5, "num_turns": 1, "usage": {"input_tokens": 10, "output_tokens": 2}}
    if flag(argv, "--json-schema"):
        result["structured_output"] = {"ok": True}
    emit({"event": "result", "result": result})
    if "LINGER" in prompt:
        time.sleep(60)
    return 0


CANNED = {
    ("--version",): "1.5.0-fake\n",
    ("models",): "Fetching available models...\nfake-model\tFake Model\nother-model\tOther Model\n",
    ("agents",): "default\nreviewer\n",
    ("usage", "--json"): json.dumps({"command": {"data": {"groups": [{"name": "Fake", "remaining": 0.5}]}}}),
    ("plugin", "list", "--json"): json.dumps([{"name": "p1", "enabled": True}]),
    ("conversations", "list"): (
        "Saved conversations: 2 (total 1.0 MB)\n\nID                                    SIZE    MODIFIED          "
        "STATUS  TITLE\n"
        "11111111-2222-3333-4444-555555555555  0.5 MB  2026-01-01 10:00  idle    First task\n"
        "66666666-7777-8888-9999-000000000000  0.5 MB  2026-01-02 11:00  idle    Second task\n"),
}


def main():
    # The real agy writes UTF-8 whatever the console code page is.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    argv = sys.argv[1:]
    Path("argv.json").write_text(json.dumps(argv), encoding="utf-8")
    if any(a.startswith("--print=") for a in argv):
        return run(argv)
    for key, text in CANNED.items():
        if tuple(argv[: len(key)]) == key:
            print(text)
            return 0
    if argv[:2] == ["plugin", "validate"]:
        print(json.dumps({"name": "p1", "findings": []}))
        return 0
    # mcp / plugin / remote-control / conversations clean ...: echo the arguments
    print("ran: " + " ".join(argv))
    return 0


if __name__ == "__main__":
    sys.exit(main())
