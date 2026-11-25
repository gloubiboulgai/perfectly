from typing import Annotated

from pydantic import Field

from vivia import lineage
from vivia.tools import tool

# --- format ---


def _report(edges: list[dict[str, str]], columns: bool) -> str:
    if not edges:
        return "Aucune arete : ni INSERT, MERGE, UPDATE ou CREATE AS, ni SELECT avec `target`."
    lines = [
        f"- `{e['source']}` -> `{e['target']}`"
        + (f" ({e['kind']})" if e["kind"] != "valeur" else "")
        for e in edges
    ]
    return lineage.to_mermaid(edges, columns) + "\n".join(lines)


# --- tool ---


@tool
def get_lineage(
    sql: Annotated[
        str,
        Field(
            description="Oracle SQL script: INSERT, MERGE, UPDATE, CREATE AS, or a SELECT with "
            "`target` (e.g. 'INSERT INTO T (A) SELECT X FROM S')."
        ),
    ],
    columns: Annotated[
        bool, Field(description="True: column-level lineage. False: table-level lineage.")
    ] = False,
    target: Annotated[
        str,
        Field(
            description="Table written by a bare SELECT, as the ETL tool does "
            "(e.g. 'SDETRG.P_TIERS'). Empty: bare SELECTs are ignored."
        ),
    ] = "",
) -> str:
    """Trace the source -> target lineage of an Oracle SQL script, by table or by column.

    Returns a Mermaid graph, then the list of edges.

    Example: get_lineage("INSERT INTO T (A) SELECT X FROM S", columns=True)
    """
    return _report(lineage.lineage(sql, columns=columns, target=target or None), columns)
