from typing import Annotated, Literal

from pydantic import Field

from vivia.oracle import client
from vivia.tools import tool

LIMIT = 25

# --- queries ---

SEARCH = """
    SELECT owner, object_name, object_type, comments FROM (
      SELECT t.owner, t.table_name object_name, 'TABLE' object_type, c.comments
      FROM all_tables t LEFT JOIN all_tab_comments c
        ON c.owner = t.owner AND c.table_name = t.table_name
      WHERE t.table_name LIKE :needle {filter_t}
      UNION
      SELECT v.owner, v.view_name, 'VIEW', c.comments
      FROM all_views v LEFT JOIN all_tab_comments c
        ON c.owner = v.owner AND c.table_name = v.view_name
      WHERE v.view_name LIKE :needle {filter_v}
      UNION
      SELECT DISTINCT t.owner, t.table_name, 'TABLE (commentaire)', c.comments
      FROM all_col_comments c JOIN all_tables t
        ON t.owner = c.owner AND t.table_name = c.table_name
      WHERE c.comments LIKE :needle {filter_t}
    )
    ORDER BY owner, object_name
"""

# --- format ---


def _report(text: str, zone: str | None, rows: list[tuple]) -> str:
    if not rows:
        return f"Aucun resultat pour « {text} »" + (f" en zone {zone}" if zone else "")
    lines = [f"- `{o}.{n}` ({t}){f' — {c}' if c else ''}" for o, n, t, c in rows]
    if len(rows) >= LIMIT:
        lines.append(f"\n… limite a {LIMIT} resultats, preciser `zone` ou le texte.")
    return "\n".join(lines)


# --- tool ---


@tool
def search_objects(
    text: Annotated[
        str,
        Field(
            description="Substring searched in table/view names and comments, case-insensitive, "
            "no SQL wildcard (e.g. 'tiers')."
        ),
    ],
    zone: Annotated[
        Literal["SDA", "SDE", "DMD", "SIN", "SIG"] | None,
        Field(description="Schema prefix filter: SDA, SDE, DMD, SIN or SIG. Omitted: every zone."),
    ] = None,
) -> str:
    """Search tables and views by name or comment (25 results at most).

    `zone` keeps the schemas of one zone (e.g. "DMD" -> DMDSTG, DMDTRG, DMDINT).

    Example: search_objects("flux", zone="SDE")
    """
    params = {"needle": f"%{text.upper()}%"}
    filter_t = filter_v = ""
    if zone:
        params["zone"] = f"{zone}%"
        filter_t, filter_v = "AND t.owner LIKE :zone", "AND v.owner LIKE :zone"
    sql = SEARCH.format(filter_t=filter_t, filter_v=filter_v)
    return _report(text, zone, client.fetch(sql, params, max_rows=LIMIT)[1])
