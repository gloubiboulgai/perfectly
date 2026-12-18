from typing import Annotated

from pydantic import Field

from vivia.display import Display
from vivia.lineage import graph
from vivia.tools import tool

# --- tool ---


@tool
def find_impacts(
    column: Annotated[
        str,
        Field(
            description="Column whose downstream uses are listed, 'SCHEMA.TABLE.COLUMN' or "
            "'TABLE.COLUMN'; 'TABLE.*' for every column of the table "
            "(e.g. 'SDESTG.T_CLIENT.CD_TIERS')."
        ),
    ],
    zoom: Annotated[
        str | None,
        Field(
            description="Chain, then 'CHAIN.FLOW', to detail a lineage too large to list "
            "(e.g. 'DMD_LOAD' then 'DMD_LOAD.D_TIERS')."
        ),
    ] = None,
) -> Display:
    """List every column fed or filtered by a column, across every ETL operation and view.

    Use it before changing or dropping a column, or a whole table with 'TABLE.*'. Values touched
    and rows touched (the column filters or joins a table) are listed apart.
    get_operation(flow, operation_nr) shows a hop. A large lineage is summarized by chain: zoom
    on one, then on one of its flows.

    Example: find_impacts("SDESTG.T_CLIENT.CD_TIERS")
    """
    return graph.report(column, upstream=False, zoom=zoom)
