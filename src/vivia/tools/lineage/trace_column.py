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
            "(e.g. 'SDETRG.F_AF_PMNT_DTL.MT_PMNT')."
        ),
    ],
) -> str:
    """Trace where a column comes from, across every ETL operation and view, up to its origins.

    Includes the filter columns that choose its rows, shown on the whole table `T.*`. Each hop
    names its operation: get_operation(flow, operation_nr) shows the transformation.

    Example: trace_column("SDETRG.F_AF_PMNT_DTL.MT_PMNT")
    """
    return graph.report(column, upstream=True)
