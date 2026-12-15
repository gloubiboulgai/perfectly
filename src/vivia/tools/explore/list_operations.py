from typing import Annotated

from pydantic import Field

from vivia.oracle import client, framework
from vivia.oracle.format import markdown_table
from vivia.tools import tool

LIMIT = 500

# --- format ---

COLUMNS = ["chaine", "flux", "op", "description", "table cible", "lignes SQL"]


def _report(chain: str, flow: str | None, rows: list[tuple]) -> str:
    if not rows:
        return f"Aucune operation pour {chain}{f'.{flow}' if flow else ''}."
    return markdown_table(COLUMNS, rows, LIMIT)


# --- tool ---


@tool
def list_operations(
    chain: Annotated[str, Field(description="ELT chain name (e.g. 'SDE_LOAD').")],
    flow: Annotated[
        str | None,
        Field(description="Flow of the chain (e.g. 'P_TIERS'). Omitted: the whole chain."),
    ] = None,
) -> str:
    """List the operations of a flow or chain: number, description, target, SQL size in lines.

    Operations come in execution order, 500 at most.

    Example: list_operations("SDE_LOAD", "P_TIERS")
    """
    where, params = ["chain_name = :chain"], {"chain": chain.strip().upper()}
    if flow:
        where.append("flow_name = :flow")
        params["flow"] = flow.strip().upper()
    sql = framework.current_operations(" AND ".join(where), count_lines=True)
    return _report(chain, flow, client.fetch(sql, params, max_rows=LIMIT + 1)[1])
