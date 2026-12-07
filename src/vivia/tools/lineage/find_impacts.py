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
            "'TABLE.COLUMN' (e.g. 'SDESTG.T_CLIENT.CD_TIERS')."
        ),
    ],
) -> Display:
    """List every column fed or filtered by a column, across every ETL operation and view.

    Use it before changing or dropping a column. Values touched and rows touched (the column
    filters or joins a table) are listed apart. get_operation(flow, operation_nr) shows a hop.

    Example: find_impacts("SDESTG.T_CLIENT.CD_TIERS")
    """
    return graph.report(column, upstream=False)
