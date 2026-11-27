from typing import Annotated

from pydantic import Field

from vivia.oracle import client, framework
from vivia.tools import tool

# --- queries ---

# Sources en cours de validite d'une cible (le flux porte le nom de sa table).
SOURCES = (
    "SELECT DISTINCT source_application_code, source_name FROM ({source}) "
    "WHERE target_name = :target AND validity_end_date > SYSDATE "
    "ORDER BY source_application_code, source_name"
)
COLUMNS = "source_application_code, source_name, target_name, validity_end_date"

# --- format ---


def _report(table: str, rows: list[tuple]) -> str:
    if not rows:
        return f"Aucune source declaree dans V_M_TRAC_DATA pour {table}."
    return "\n".join([f"## Sources de {table}", *(f"- `{name}` ({zone})" for zone, name in rows)])


# --- tool ---


@tool
def get_dependencies(
    table: Annotated[str, Field(description="Table name without schema (e.g. 'P_FLUX').")],
) -> str:
    """List the source tables of `table` declared in V_M_TRAC_DATA, with their zone.

    Call it again on a source to climb one more level.

    Example: get_dependencies("F_OPERATION")
    """
    table = table.strip().upper()
    sql = SOURCES.format(source=framework.select(framework.TRAC_DATA, COLUMNS))
    return _report(table, client.fetch(sql, {"target": table})[1])
