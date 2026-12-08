from typing import Annotated

from pydantic import Field

from vivia.display import Display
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
    zoom: Annotated[
        str | None,
        Field(
            description="Chain, then 'CHAIN.FLOW', to detail a lineage too large to list "
            "(e.g. 'DMD_LOAD' then 'DMD_LOAD.D_TIERS')."
        ),
    ] = None,
) -> Display:
    """Trace where a column comes from, across every ETL operation and view, up to its origins.

    The columns that filter its rows are listed apart. Each hop names its operation:
    get_operation(flow, operation_nr) shows the transformation. A large lineage is summarized by
    chain: zoom on one, then on one of its flows.

    Example: trace_column("SDETRG.F_AF_PMNT_DTL.MT_PMNT")
    """
    return graph.report(column, upstream=True, zoom=zoom)
