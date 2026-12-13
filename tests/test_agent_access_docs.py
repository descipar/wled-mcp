"""Issue #284: the documented read-only agent context stays true to the tool registry.

docs/AGENT-ACCESS.md carries a tool list, a command line and TOML examples for the default
read-only agent context. This test keeps them in step with the registry expectation
(``tests/tool_contract.py``) and with the real parser and validator. Mock only: the server is
served in-process over the mock fleet of ``tests.test_access_profiles``; no network, no device.
It guards the documented default against drift; it does not show the live agent context.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest
from mcp.client import Client

from tests.test_access_profiles import served
from tests.tool_contract import CONTROL, MANAGE, READ, expected_names, names_of
from wled_mcp.cli import build_parser
from wled_mcp.config import access_policy, validate_document

DOC = Path(__file__).resolve().parents[1] / "docs/AGENT-ACCESS.md"
DEVICE = '[[devices]]\nid = "desk"\nname = "Example desk"\nbase_url = "http://192.0.2.10"\n'


def blocks(language: str, tag: str) -> list[str]:
    return re.findall(rf"```{language} {tag}\n(.*?)```", DOC.read_text("utf-8"), re.S)


def listed(tag: str) -> list[str]:
    found = blocks("text", tag)
    assert len(found) == 1, f"AGENT-ACCESS.md needs exactly one {tag} block"
    return found[0].split()


def test_documented_tool_lists_equal_the_registry_classes():
    assert set(listed("agent-readonly-tools")) == names_of(READ)
    assert len(listed("agent-readonly-tools")) == len(names_of(READ))
    assert set(listed("agent-write-tools")) == names_of(CONTROL, MANAGE)
    assert len(listed("agent-write-tools")) == len(names_of(CONTROL, MANAGE))


def test_documented_counts_match_the_registry():
    text = DOC.read_text("utf-8")
    total = len(names_of(READ, CONTROL, MANAGE))
    assert f"{len(names_of(READ))} of the {total} tools" in text
    assert f"`{len(names_of(READ))}` followed by exactly the {len(names_of(READ))} names" in text
    assert f"The {len(names_of(CONTROL, MANAGE))} tools that must be absent" in text


def test_documented_command_line_selects_the_read_only_profile():
    commands = blocks("text", "agent-readonly-example")
    assert len(commands) == 1
    tokens = shlex.split(commands[0].replace("\\\n", " "))
    assert tokens[0] == "wled-mcp"
    args = build_parser().parse_args(tokens[1:])
    assert args.profile == "read-only"
    assert args.transport == "streamable-http"
    assert args.allowed_host == ["wled-mcp-ro:8000"]
    assert args.command is None


def test_documented_toml_examples_validate_with_the_intended_policy():
    (read_only,) = blocks("toml", "agent-readonly-example")
    policy = access_policy(validate_document((read_only + DEVICE).encode()))
    assert policy.profile == "read-only"
    assert not policy.caps

    (caps,) = blocks("toml", "agent-write-caps-example")
    validated = validate_document(caps.encode())
    capped = access_policy(validated)
    assert capped.profile == "full"
    assert {device.id: device.max_class for device in validated.devices} == {
        "bench": None,
        "desk": "read",
    }
    assert [device for device, cap in capped.caps.items() if cap == READ] == ["desk"]


@pytest.mark.anyio
async def test_documented_profile_serves_exactly_the_read_class_and_no_write_name(tmp_path):
    (read_only,) = blocks("toml", "agent-readonly-example")
    profile = access_policy(validate_document((read_only + DEVICE).encode())).profile
    server, _, _ = served(tmp_path, profile)
    async with Client(server) as client:
        names = [tool.name for tool in (await client.list_tools()).tools]
    assert sorted(names) == sorted(listed("agent-readonly-tools"))
    assert names == expected_names("read-only")
    assert not set(names) & set(listed("agent-write-tools"))
