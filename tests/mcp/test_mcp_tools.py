"""The tool schemas declare exactly what the dispatcher reads (ticket tkt_ad9dd338c7)."""

from __future__ import annotations

import ast
import inspect
import textwrap

from agentplane.api.plan_body import plan_arguments
from agentplane.mcp.http import MCP_TOOLS, McpHttpHandler

_SCHEMAS = {tool["name"]: tool["inputSchema"]["properties"] for tool in MCP_TOOLS}


def _compared(node: ast.AST, variable: str) -> set[str]:
    """String constants that ``node`` compares ``variable`` with."""
    return {
        str(cmp.comparators[0].value)
        for cmp in ast.walk(node)
        if isinstance(cmp, ast.Compare)
        and isinstance(cmp.left, ast.Name)
        and cmp.left.id == variable
        and isinstance(cmp.comparators[0], ast.Constant)
    }


def _read_arguments(node: ast.AST) -> set[str]:
    """Keys read as ``args["x"]`` or ``args.get("x")``."""
    keys: set[str] = set()
    for child in ast.walk(node):
        key: ast.expr | None = None
        if isinstance(child, ast.Subscript) and isinstance(child.value, ast.Name):
            key = child.slice if child.value.id == "args" else None
        elif isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
            owner = child.func.value
            if isinstance(owner, ast.Name) and owner.id == "args" and child.func.attr == "get":
                key = child.args[0]
        if isinstance(key, ast.Constant):
            keys.add(str(key.value))
    return keys


def _dispatched() -> dict[str, tuple[set[str], set[str]]]:
    source = textwrap.dedent(inspect.getsource(McpHttpHandler._dispatch_tool))
    function = ast.parse(source).body[0]
    assert isinstance(function, ast.FunctionDef)
    found: dict[str, tuple[set[str], set[str]]] = {}
    for branch in (s for s in function.body if isinstance(s, ast.If)):
        for name in _compared(branch.test, "name"):
            found[name] = (_compared(branch, "action"), _read_arguments(branch))
    return found


def test_schemas_declare_the_actions_and_arguments_the_dispatcher_reads() -> None:
    dispatched = _dispatched()
    assert set(dispatched) == set(_SCHEMAS)
    for name, (actions, arguments) in dispatched.items():
        props = _SCHEMAS[name]
        assert set(props.get("action", {}).get("enum", [])) == actions, name
        assert arguments <= set(props), f"{name}: undeclared {arguments - set(props)}"
        assert "agent_id" in props, name


def test_plane_task_declares_every_submit_plan_field() -> None:
    assert set(plan_arguments({})) <= set(_SCHEMAS["plane_task"])


def test_descriptions_name_every_action() -> None:
    for tool in MCP_TOOLS:
        for action in tool["inputSchema"]["properties"].get("action", {}).get("enum", []):
            assert action in tool["description"], f"{tool['name']}.{action}"
