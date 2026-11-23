"""Outils de lineage SQL."""

from fastmcp import FastMCP

from vivia.tools.lineage.sql_lineage import sql_lineage

mcp = FastMCP("vivia-lineage")
mcp.tool(sql_lineage)
