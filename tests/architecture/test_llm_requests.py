"""No prefill and no forced tool_choice anywhere in the code (plan D2, Task 15).

Newer Claude models answer an assistant prefill or a forced tool_choice with a 400, and
structured outputs make both unnecessary. The scan is syntactic, so it also catches code
that would only run on a rarely used path.
"""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "jobagent"


def violations(source: str) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.keyword) and node.arg == "tool_choice":
            found.append(f"line {node.value.lineno}: tool_choice argument")
        if isinstance(node, ast.Constant) and node.value == "tool_choice":
            found.append(f"line {node.lineno}: 'tool_choice' key")
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if (
                    isinstance(key, ast.Constant)
                    and key.value == "role"
                    and isinstance(value, ast.Constant)
                    and value.value == "assistant"
                ):
                    found.append(f"line {node.lineno}: assistant message (prefill)")
        if isinstance(node, ast.keyword) and node.arg == "role":
            if isinstance(node.value, ast.Constant) and node.value.value == "assistant":
                found.append(f"line {node.value.lineno}: assistant message (prefill)")
    return found


def test_scan_catches_each_forbidden_pattern():
    assert violations("client.create(tool_choice={'type': 'tool', 'name': 'x'})")
    assert violations("body = {'tool_choice': 'any'}")
    assert violations(
        "messages = [{'role': 'user', 'content': 'q'}, {'role': 'assistant', 'content': '{'}]"
    )
    assert violations("Msg(role='assistant', content='{')")
    assert not violations("messages = [{'role': 'user', 'content': 'q'}]")
    assert not violations("assert body['x'] == 1")


def test_no_prefill_or_forced_tool_choice_in_src():
    files = sorted(SRC.rglob("*.py"))
    assert any(f.name == "anthropic_provider.py" for f in files)  # the scan sees the providers
    bad = {
        str(f.relative_to(SRC)): found
        for f in files
        if (found := violations(f.read_text(encoding="utf-8")))
    }
    assert bad == {}
