"""MCP protocol and tool schema tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run_mcp(messages: list[dict]) -> list[dict]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env["SHIORI_BASE_URL"] = "https://shiori.example"
    env["SHIORI_SESSION_ID"] = "test-session"
    proc = subprocess.Popen(
        [sys.executable, "-m", "shiori_mcp"],
        cwd=ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    # Keep stdin open until every request has been answered. Closing it straight
    # away races the server's shutdown and intermittently drops the last reply.
    assert proc.stdin is not None and proc.stdout is not None
    pending = {m["id"] for m in messages if "id" in m}
    responses: list[dict] = []
    try:
        for message in messages:
            proc.stdin.write(json.dumps(message) + "\n")
            proc.stdin.flush()
        while pending:
            line = proc.stdout.readline()
            if not line:
                break
            if not line.strip():
                continue
            response = json.loads(line)
            responses.append(response)
            pending.discard(response.get("id"))
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=30)
        finally:
            proc.kill()
        stderr = proc.stderr.read() if proc.stderr else ""
    assert not pending, f"no reply for request ids {sorted(pending)}"
    assert "Traceback" not in stderr
    return responses


def test_tools_list_has_complete_descriptions() -> None:
    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "1.0.0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    responses = _run_mcp(messages)
    listed = next(r for r in responses if r.get("id") == 2)
    tools = listed["result"]["tools"]
    names = {t["name"] for t in tools}

    assert len(tools) >= 12
    assert "shiori_health_check" in names
    assert "shiori_list_bookmarks" in names
    assert "shiori_get_bookmark_by_url" in names
    assert "shiori_update_bookmark_fields" in names
    assert "shiori_add_bookmark" in names
    assert "shiori_delete_bookmark" in names
    assert "shiori_delete_bookmarks" in names
    assert "shiori_list_tags" in names
    delete_many = next(t for t in tools if t["name"] == "shiori_delete_bookmarks")
    delete_props = delete_many["inputSchema"]["properties"]
    assert "ids" in delete_props
    assert "ids_json" not in delete_props

    for tool in tools:
        assert tool.get("description"), f"missing tool description: {tool['name']}"
        properties = tool.get("inputSchema", {}).get("properties", {})
        for param_name, schema in properties.items():
            assert schema.get("description"), f"{tool['name']}.{param_name} missing description"


def test_missing_base_url_fails_cleanly() -> None:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env.pop("SHIORI_BASE_URL", None)
    proc = subprocess.run(
        [sys.executable, "-m", "shiori_mcp"],
        cwd=ROOT,
        input="",
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert proc.returncode == 1
    assert "SHIORI_BASE_URL is required" in proc.stderr


def test_invalid_timeout_fails_cleanly() -> None:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env["SHIORI_BASE_URL"] = "https://shiori.example"
    env["SHIORI_TIMEOUT"] = "not-a-number"
    proc = subprocess.run(
        [sys.executable, "-m", "shiori_mcp"],
        cwd=ROOT,
        input="",
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert proc.returncode == 1
    assert "SHIORI_TIMEOUT must be a number" in proc.stderr


def test_delete_ids_reject_booleans() -> None:
    import pytest
    from pydantic import StrictInt, TypeAdapter, ValidationError

    from shiori_mcp.tools import _parse_bookmark_ids

    # true/false would otherwise become ids 1 and 0 and delete the wrong bookmarks.
    with pytest.raises(ValueError):
        _parse_bookmark_ids("[true, false]")
    with pytest.raises(ValueError):
        _parse_bookmark_ids([True])
    assert _parse_bookmark_ids("[1, 2]") == [1, 2]
    with pytest.raises(ValidationError):
        TypeAdapter(list[StrictInt] | str).validate_python([True])
