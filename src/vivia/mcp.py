"""Serveur MCP : importe tous les modules de `vivia.tools`, chaque `@tool` s'y enregistre."""

import importlib
import pkgutil

from fastmcp import FastMCP

from vivia import tools

for module in pkgutil.walk_packages(tools.__path__, "vivia.tools."):
    importlib.import_module(module.name)

mcp = FastMCP("vivia")
for fn in tools.TOOLS:
    mcp.tool(fn)


def main() -> None:
    mcp.run(transport="http", host="0.0.0.0", port=8000)
