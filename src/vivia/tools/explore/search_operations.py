from typing import Annotated

from pydantic import Field

from vivia.oracle import client, framework
from vivia.oracle.format import operation_title, truncate
from vivia.tools import tool

LIMIT = 25

# --- queries ---

SEARCH = (
    "SELECT chain_name, flow_name, operation_nr, operation_description, target_table, operation "
    "FROM ({source}) WHERE validity_end_date > SYSDATE AND (UPPER(flow_name) LIKE :needle "
    "OR UPPER(operation_description) LIKE :needle OR UPPER(operation) LIKE :needle) "
    "ORDER BY chain_name, flow_name, operation_nr"
)

# --- format ---


def _report(text: str, rows: list[tuple]) -> str:
    if not rows:
        return f"Aucune operation ne contient « {text} »."
    lines = [f"## Operations contenant « {text} »"]
    for *head, sql in rows[:LIMIT]:
        lines.append(f"- {operation_title(*head)}")
        hits = [
            (i, ln)
            for i, ln in enumerate((sql or "").splitlines(), 1)
            if text.upper() in ln.upper()
        ]
        lines += [f"  - l.{i} : `{ln.strip()[:160]}`" for i, ln in hits[:3]]
        if len(hits) > 3:
            lines.append(f"  - ... {len(hits) - 3} autres lignes")
    if len(rows) > LIMIT:
        lines.append(f"\n(plus de {LIMIT} operations : affiner `text`)")
    return truncate("\n".join(lines))


# --- tool ---


@tool
def search_operations(
    text: Annotated[
        str,
        Field(description="Case-insensitive substring (e.g. 'SDETRG.P_TIERS' or 'NVL(')."),
    ],
) -> str:
    """Find operations whose flow name, description or SQL contains `text` (25 at most).

    For the SQL, the matching lines are returned (numbered), not the whole statement: read it
    with get_operation.

    Example: search_operations("SDETRG.P_TIERS")
    """
    sql = SEARCH.format(source=framework.operations())
    rows = client.fetch(sql, {"needle": f"%{text.strip().upper()}%"}, max_rows=LIMIT + 1)[1]
    return _report(text, rows)
