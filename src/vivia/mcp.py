"""Serveur MCP : importe tous les modules de `vivia.tools`, chaque `@tool` s'y enregistre. Un
outil qui renvoie `Display` est rattache a l'app `display.URI`."""

import functools
import importlib
import inspect
import pkgutil
from collections.abc import Callable

from fastmcp import FastMCP
from fastmcp.apps import AppConfig
from fastmcp.tools import ToolResult

from vivia import display, tools

for module in pkgutil.walk_packages(tools.__path__, "vivia.tools."):
    importlib.import_module(module.name)


def _displayed(fn: Callable[..., str]) -> Callable[..., ToolResult]:
    """Le texte au modele, le `meta` d'un `Display` a l'app (une erreur est un simple texte)."""

    @functools.wraps(fn)
    def run(*args: object, **kwargs: object) -> ToolResult:
        text = fn(*args, **kwargs)
        return ToolResult(str(text), meta=getattr(text, "meta", None))

    return run


def build(fns: list[Callable[..., str]]) -> FastMCP:
    """Un serveur MCP qui expose les outils `fns` et l'app d'affichage."""
    server = FastMCP("vivia")
    for fn in fns:
        if inspect.signature(fn).return_annotation is display.Display:
            app = AppConfig(resource_uri=display.URI)
            server.tool(_displayed(fn), app=app, output_schema=None)
        else:
            server.tool(fn)
    server.resource(display.URI)(display_app)
    return server


def display_app() -> str:
    return display.HTML.read_text(encoding="utf-8")


mcp = build(tools.TOOLS)


def main() -> None:
    mcp.run(transport="http", host="0.0.0.0", port=8000)
