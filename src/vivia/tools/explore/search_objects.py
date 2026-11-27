import re
from typing import Annotated, Literal

from pydantic import Field

from vivia.oracle import client
from vivia.tools import tool

LIMIT = 300

# --- queries ---

# Une ligne par objet, ou par colonne dont le commentaire contient le texte.
SEARCH = """
    SELECT owner, object_name, comments FROM (
      SELECT t.owner, t.table_name object_name, c.comments
      FROM all_tables t LEFT JOIN all_tab_comments c
        ON c.owner = t.owner AND c.table_name = t.table_name
      WHERE t.table_name LIKE :needle {filter_t}
      UNION
      SELECT v.owner, v.view_name, c.comments
      FROM all_views v LEFT JOIN all_tab_comments c
        ON c.owner = v.owner AND c.table_name = v.view_name
      WHERE v.view_name LIKE :needle {filter_v}
      UNION
      SELECT t.owner, t.table_name, c.column_name || ' : ' || c.comments
      FROM all_col_comments c JOIN all_tables t
        ON t.owner = c.owner AND t.table_name = c.table_name
      WHERE c.comments LIKE :needle {filter_t}
    )
    ORDER BY owner, object_name
"""

# Variantes d'une meme vue d'interface : V_X$C, V_X$V, V_X$CV sont V_X.
_VARIANT = re.compile(r"\$(C|V|CV)$")

# --- format ---


def _report(text: str, zone: str | None, rows: list[tuple]) -> str:
    if not rows:
        return f"Aucun resultat pour « {text} »" + (f" en zone {zone}" if zone else "")
    # {schema: {nom sans variante: ({noms reels}, [commentaires])}}
    found: dict[str, dict[str, tuple[set[str], list[str]]]] = {}
    for owner, name, comment in rows:
        names, notes = found.setdefault(owner, {}).setdefault(_VARIANT.sub("", name), (set(), []))
        names.add(name)
        if comment and comment not in notes:
            notes.append(comment)
    lines = []
    for owner, objects in found.items():
        lines += ["", f"## {owner}"]
        for base, (names, notes) in objects.items():
            first, *others = sorted(names, key=lambda n: (len(n), n))
            shown = ", ".join([first, *(n.removeprefix(base) for n in others)])
            lines.append(shown + (f" — {' ; '.join(notes)}" if notes else ""))
    if len(rows) >= LIMIT:
        lines.append(f"\n… limite a {LIMIT} resultats, preciser `zone` ou le texte.")
    return "\n".join(lines).strip()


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
    """Search tables and views by name or comment (300 results at most), grouped by schema.

    `zone` keeps the schemas of one zone (e.g. "DMD" -> DMDSTG, DMDTRG, DMDINT). The $C, $V and
    $CV variants of a view are listed on the line of the view.

    Example: search_objects("flux", zone="SDE")
    """
    params = {"needle": f"%{text.upper()}%"}
    filter_t = filter_v = ""
    if zone:
        params["zone"] = f"{zone}%"
        filter_t, filter_v = "AND t.owner LIKE :zone", "AND v.owner LIKE :zone"
    sql = SEARCH.format(filter_t=filter_t, filter_v=filter_v)
    return _report(text, zone, client.fetch(sql, params, max_rows=LIMIT)[1])
