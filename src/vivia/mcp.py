"""Serveur MCP : sert les outils de `TOOLS`, listes a la main ; un module de `vivia.tools` absent
de la liste n'est pas servi. Un outil qui renvoie `Display` est rattache a l'app `display.URI`."""

import functools
import inspect
from collections.abc import Callable

from fastmcp import FastMCP
from fastmcp.apps import AppConfig
from fastmcp.tools import ToolResult

from vivia import display
from vivia.tools.documentation.describe_operation import describe_operation
from vivia.tools.documentation.find_operations import find_operations
from vivia.tools.documentation.find_tables import find_tables
from vivia.tools.explore.check_grain import check_grain
from vivia.tools.explore.describe_table import describe_table
from vivia.tools.explore.get_dependencies import get_dependencies
from vivia.tools.explore.get_operation import get_operation
from vivia.tools.explore.list_distinct_values import list_distinct_values
from vivia.tools.explore.list_operations import list_operations
from vivia.tools.explore.lookup_glossary import lookup_glossary
from vivia.tools.explore.run_select import run_select
from vivia.tools.explore.search_objects import search_objects
from vivia.tools.explore.search_sql import search_sql
from vivia.tools.lineage.find_impacts import find_impacts
from vivia.tools.lineage.get_code_dependencies import get_code_dependencies
from vivia.tools.lineage.trace_column import trace_column

# Outils servis, dans l'ordre ou le modele les voit.
TOOLS: list[Callable[..., str]] = [
    # documentation des chaines
    describe_operation,
    find_operations,
    find_tables,
    # exploration de la base
    check_grain,
    describe_table,
    get_dependencies,
    get_operation,
    list_distinct_values,
    list_operations,
    lookup_glossary,
    run_select,
    search_objects,
    search_sql,
    # graphe de lignage
    find_impacts,
    get_code_dependencies,
    trace_column,
]

mcp = FastMCP("vivia")


def _displayed(fn: Callable[..., str]) -> Callable[..., ToolResult]:
    """Le texte au modele, le `meta` d'un `Display` a l'app (une erreur est un simple texte)."""

    @functools.wraps(fn)
    def run(*args: object, **kwargs: object) -> ToolResult:
        text = fn(*args, **kwargs)
        return ToolResult(str(text), meta=getattr(text, "meta", None))

    return run


for fn in TOOLS:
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
