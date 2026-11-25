from typing import Annotated

from pydantic import Field

from vivia.lineage import graph
from vivia.tools import tool

# --- tool ---


@tool
def trace_column(
    column: Annotated[
        str,
        Field(
            description="Column to trace, 'SCHEMA.TABLE.COLUMN' or 'TABLE.COLUMN' "
            "(e.g. 'DMDTRG.W_CLIENT_360.MONTANT_TOTAL')."
        ),
    ],
) -> str:
    """Trace where a column comes from, across every ETL operation and view, up to its origins.

    The columns that filter its rows are listed apart. Each hop names its operation:
    get_operation(flow, operation_nr) shows the transformation.

    Example: trace_column("DMDTRG.W_CLIENT_360.MONTANT_TOTAL")
    """
    return graph.report(column, upstream=True)
