"""Serveur MCP : importe tous les modules de `vivia.tools`, chaque `@tool` s'y enregistre. Un
outil qui renvoie `Display` est rattache a l'app `display.URI`. Les methodes qui enchainent
plusieurs outils (analyse d'impact) sont dans `INSTRUCTIONS`, que le client ajoute au prompt
systeme."""

import functools
import importlib
import inspect
import pkgutil
from collections.abc import Callable
from pathlib import Path

from fastmcp import FastMCP
from fastmcp.apps import AppConfig
from fastmcp.tools import ToolResult

from vivia import display, tools

for module in pkgutil.walk_packages(tools.__path__, "vivia.tools."):
    importlib.import_module(module.name)

INSTRUCTIONS = Path("src/vivia/instructions.md")

mcp = FastMCP("vivia", instructions=INSTRUCTIONS.read_text(encoding="utf-8"))


def _displayed(fn: Callable[..., str]) -> Callable[..., ToolResult]:
    """Le texte au modele, le `meta` d'un `Display` a l'app (une erreur est un simple texte)."""

    @functools.wraps(fn)
    def run(*args: object, **kwargs: object) -> ToolResult:
        text = fn(*args, **kwargs)
        return ToolResult(str(text), meta=getattr(text, "meta", None))

    return run


for fn in tools.TOOLS:
    if inspect.signature(fn).return_annotation is display.Display:
        app = AppConfig(resource_uri=display.URI)
        mcp.tool(_displayed(fn), app=app, output_schema=None)
    else:
        mcp.tool(fn)


@mcp.resource(display.URI)
def display_app() -> str:
    return display.HTML.read_text(encoding="utf-8")


def main() -> None:
    mcp.run(transport="http", host="0.0.0.0", port=8000)
