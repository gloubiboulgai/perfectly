from typing import Annotated

from pydantic import Field

from vivia.oracle import client, framework
from vivia.oracle.format import operation_title
from vivia.tools import tool

MAX_SQL_CHARS = 200_000

# --- queries ---

OPERATIONS = (
    "SELECT chain_name, flow_name, operation_nr, operation_description, target_table, operation "
    "FROM ({source}) WHERE validity_end_date > SYSDATE AND {where} "
    "ORDER BY chain_name, flow_name, operation_nr"
)

# --- format ---


def _report(flow: str, rows: list[tuple]) -> str:
    """SQL complet jusqu'a MAX_SQL_CHARS ; au-dela, refus (flux) ou troncature (une operation)."""
    if not rows:
        return f"Aucune operation pour le flux {flow}. Chercher le flux avec find_operations."
    text = "\n\n".join(f"### {operation_title(*r[:5])}\n```sql\n{r[5] or ''}\n```" for r in rows)
    if len(text) <= MAX_SQL_CHARS:
        return text
    if len(rows) > 1:
        sizes = [f"- op {nr} : {len(sql or ''):,} caracteres" for _, _, nr, *_, sql in rows]
        return "\n".join(
            [
                f"SQL du flux {flow} trop long ({len(text):,} caracteres > {MAX_SQL_CHARS:,}) : "
                "rappeler get_operation avec `operation_nr` pour une operation a la fois.",
                *sizes,
            ]
        )
    return (
        f"ATTENTION : SQL tronque a {MAX_SQL_CHARS:,} caracteres sur {len(text):,}. "
        "La fin de l'operation manque.\n\n" + text[:MAX_SQL_CHARS]
    )


# --- tool ---


@tool
def get_operation(
    flow: Annotated[str, Field(description="ELT flow name (e.g. 'P_TIERS').")],
    operation_nr: Annotated[
        int | None,
        Field(description="Operation number within the flow. Omitted: every operation, in order."),
    ] = None,
    chain: Annotated[
        str | None,
        Field(
            description="Chain of the flow, when its name exists in several chains "
            "(e.g. 'SDE_LOAD')."
        ),
    ] = None,
) -> str:
    """Return the full SQL of a flow's operations (or of one), with target table and description.

    Above 200,000 characters a whole flow is refused (call again with `operation_nr`) and a
    single operation is truncated, with a warning.

    Example: get_operation("P_FLUX", operation_nr=2)
    """
    where = ["flow_name = :flow"]
    params: dict[str, object] = {"flow": flow.strip().upper()}
    if operation_nr is not None:
        where.append("operation_nr = :nr")
        params["nr"] = operation_nr
    if chain:
        where.append("chain_name = :chain")
        params["chain"] = chain.strip().upper()
    sql = OPERATIONS.format(source=framework.operations(), where=" AND ".join(where))
    return _report(flow, client.fetch(sql, params, max_rows=1000)[1])
