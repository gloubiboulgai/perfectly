"""Outils d'exploration Oracle : dictionnaire, profil, recherche, requetes bornees."""

from fastmcp import FastMCP

from vivia.tools.explore.check_grain import check_grain
from vivia.tools.explore.describe_table import describe_table
from vivia.tools.explore.distinct_values import distinct_values
from vivia.tools.explore.get_dependencies import get_dependencies
from vivia.tools.explore.get_operation import get_operation
from vivia.tools.explore.glossary import glossary
from vivia.tools.explore.list_operations import list_operations
from vivia.tools.explore.run_select import run_select
from vivia.tools.explore.search_objects import search_objects
from vivia.tools.explore.search_operations import search_operations

mcp = FastMCP("vivia-explore")
for tool in (
    describe_table,
    search_objects,
    run_select,
    check_grain,
    distinct_values,
    get_dependencies,
    glossary,
    get_operation,
    search_operations,
    list_operations,
):
    mcp.tool(tool)
