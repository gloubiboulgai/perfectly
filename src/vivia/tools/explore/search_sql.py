from typing import Annotated

from pydantic import Field

from vivia.oracle import client, framework
from vivia.oracle.format import operation_title, truncate
from vivia.tools import tool

LIMIT = 25

# --- queries ---

SEARCH = (
    "SELECT chain_name, flow_name, operation_nr, operation_description, target_table, operation "
    "FROM ({source}) WHERE validity_end_date > SYSDATE AND UPPER(operation) LIKE :needle "
    "ORDER BY chain_name, flow_name, operation_nr"
)

# --- format ---


def _report(text: str, rows: list[tuple]) -> str:
    if not rows:
        return (
            f"Aucun SQL ne contient « {text} ». Pour chercher par sujet metier : find_operations."
        )
    lines = [f"## SQL contenant « {text} »"]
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
def search_sql(
    text: Annotated[
        str,
        Field(
            description="Exact fragment of code, case-insensitive "
            "(e.g. 'SDETRG.P_TIERS' or 'NVL(')."
        ),
    ],
) -> str:
    """Find operations whose SQL contains `text`, an exact fragment of code (25 at most).

    The matching lines are returned (numbered), not the whole statement: read it with
    get_operation. To search by business topic, use find_operations.

    Example: search_sql("SDETRG.P_TIERS")
    """
    sql = SEARCH.format(source=framework.operations())
    rows = client.fetch(sql, {"needle": f"%{text.strip().upper()}%"}, max_rows=LIMIT + 1)[1]
    return _report(text, rows)
