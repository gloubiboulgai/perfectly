"""Serveur MCP de comparaison : celui de `vivia.mcp`, ou trace_column et find_impacts groupent
leur detail par operation au lieu de par niveau. Memes noms, arguments et docstrings : seul le
texte renvoye au modele change, le graphe montre a l'utilisateur est le meme. Pour le bench :
`servers = ["vivia.mcp.mcp", "vivia.mcp_v2.mcp"]`. A retirer une fois le format choisi."""

import functools
from collections.abc import Callable

from vivia import tools
from vivia.display import Display
from vivia.lineage import graph
from vivia.mcp import build
from vivia.tools.lineage.find_impacts import find_impacts
from vivia.tools.lineage.trace_column import trace_column


def _by_operation(original: Callable[..., str], upstream: bool) -> Callable[..., str]:
    """`original` (nom, docstring, signature), avec le detail groupe par operation."""

    def run(column: str, zoom: str | None = None) -> Display:
        return graph.report(column, upstream, zoom, by_operation=True)

    return tools.guarded(functools.update_wrapper(run, original))


V2 = {"trace_column": _by_operation(trace_column, True)}
V2["find_impacts"] = _by_operation(find_impacts, False)
mcp = build([V2.get(fn.__name__, fn) for fn in tools.TOOLS])
