"""Tests du serveur MCP, sans LLM : un vrai client MCP appelle chaque outil.

Lancement : .venv/bin/python -m pytest -q
"""
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent


async def _call(tool: str, args: dict | None = None):
    server = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")])
    async with stdio_client(server) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            res = await s.call_tool(tool, args or {})
            text = "\n".join(c.text for c in res.content if hasattr(c, "text"))
            return res.is_error, text


def call(tool, args=None):
    return asyncio.run(_call(tool, args))


def test_tools_are_discovered():
    async def names():
        server = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")])
        async with stdio_client(server) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return {t.name for t in (await s.list_tools()).tools}
    assert asyncio.run(names()) == {"list_designs", "read_design", "lint_design", "synthesize_design", "write_design"}


def test_list_designs():
    err, text = call("list_designs")
    assert not err and "counter.v" in text and "alu.v" in text


def test_lint_clean_design():
    err, text = call("lint_design", {"filename": "counter.v"})
    assert not err and json.loads(text)["ok"] is True


def test_lint_detects_latch_and_undriven_wire():
    err, text = call("lint_design", {"filename": "buggy_mux.v"})
    data = json.loads(text)
    assert not err and data["ok"] is False
    joined = " ".join(data["warnings"])
    assert "Latch inferred" in joined and "no driver" in joined


def test_synthesize_counter():
    err, text = call("synthesize_design", {"filename": "counter.v"})
    data = json.loads(text)
    assert not err and data["ok"] and data["total_cells"] > 0
    assert any("DFF" in c for c in data["cells_by_type"])      # le compteur contient des bascules


def test_path_traversal_is_refused():
    err, text = call("read_design", {"filename": "../server.py"})
    assert err and "invalide" in text


def test_write_refuses_overwrite():
    err, text = call("write_design", {"filename": "alu.v", "source": "module x; endmodule"})
    assert err and "existe déjà" in text
