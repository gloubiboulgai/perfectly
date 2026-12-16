from typing import Annotated, Literal

from pydantic import Field

from vivia.display import Display
from vivia.lineage import graph, tables
from vivia.tools import tool

# --- tool ---


@tool
def get_code_dependencies(
    table: Annotated[
        str, Field(description="Table name, with or without schema (e.g. 'F_OPERATION').")
    ],
    direction: Annotated[
        Literal["up", "down"],
        Field(description="'up': every table it is loaded from; 'down': every table it feeds."),
    ] = "up",
    zoom: Annotated[
        str | None,
        Field(
            description="Chain whose links are kept, to detail a lineage too large to list "
            "(e.g. 'DMD_LOAD')."
        ),
    ] = None,
) -> Display:
    """List the table-level lineage of `table` computed from the column lineage of the SQL code.

    Same shape as get_dependencies, which reads the declared lineage (V_M_TRAC_DATA). Here a
    table only comes in through the columns actually read, never through another column of an
    intermediate table. A lineage too large is summarized by chain: zoom on one.

    Example: get_code_dependencies("F_OPERATION", direction="down")
    """
    upstream = direction == "up"
    root, links, zones = graph.table_links(table, upstream)
    origin = f"le code (lignage colonne du {graph.built()})"
    return tables.report(root, links, zones, upstream, origin, zoom)
