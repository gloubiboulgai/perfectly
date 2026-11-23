"""Outils d'exploration Oracle : dictionnaire, profil, recherche, requetes bornees."""

from fastmcp import FastMCP

from vivia.tools.explore.check_grain import check_grain as _check_grain
from vivia.tools.explore.describe_table import describe_table as _describe_table
from vivia.tools.explore.distinct_values import distinct_values as _distinct_values
from vivia.tools.explore.get_dependencies import get_dependencies as _get_dependencies
from vivia.tools.explore.get_operation import get_operation as _get_operation
from vivia.tools.explore.glossary import glossary as _glossary
from vivia.tools.explore.list_operations import list_operations as _list_operations
from vivia.tools.explore.run_select import run_select as _run_select
from vivia.tools.explore.search_objects import search_objects as _search_objects
from vivia.tools.explore.search_operations import search_operations as _search_operations

mcp = FastMCP("vivia-explore")

mcp.tool(_describe_table, name="describe_table")
mcp.tool(_search_objects, name="search_objects")
mcp.tool(_run_select, name="run_select")
mcp.tool(_check_grain, name="check_grain")
mcp.tool(_distinct_values, name="distinct_values")
mcp.tool(_get_dependencies, name="get_dependencies")
mcp.tool(_glossary, name="glossary")
mcp.tool(_get_operation, name="get_operation")
mcp.tool(_search_operations, name="search_operations")
mcp.tool(_list_operations, name="list_operations")
