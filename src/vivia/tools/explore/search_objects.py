import re
from typing import Annotated, Literal

from pydantic import Field

from vivia.oracle import client
from vivia.tools import tool

LIMIT = 300

# --- queries ---

SEARCH = """
    SELECT owner, object_name FROM all_objects
    WHERE object_type IN ('TABLE', 'VIEW') AND object_name LIKE :needle {zone}
    ORDER BY owner, object_name
"""

# Variantes d'une meme vue d'interface : V_X$C, V_X$V, V_X$CV sont V_X.
_VARIANT = re.compile(r"\$(C|V|CV)$")

# --- format ---


def _report(text: str, zone: str | None, rows: list[tuple]) -> str:
    if not rows:
        return f"Aucun resultat pour « {text} »" + (f" en zone {zone}" if zone else "")
    found: dict[str, dict[str, set[str]]] = {}  # {schema: {nom sans variante: {noms reels}}}
    for owner, name in rows:
        found.setdefault(owner, {}).setdefault(_VARIANT.sub("", name), set()).add(name)
    lines = []
    for owner, objects in found.items():
        lines += ["", f"## {owner}"]
        for base, names in objects.items():
            first, *others = sorted(names, key=lambda n: (len(n), n))
            lines.append(", ".join([first, *(n.removeprefix(base) for n in others)]))
    if len(rows) >= LIMIT:
        lines.append(f"\n… limite a {LIMIT} resultats, preciser `zone` ou le texte.")
    return "\n".join(lines).strip()


# --- tool ---


@tool
def search_objects(
    text: Annotated[
        str,
        Field(
            description="Substring searched in table and view names, case-insensitive, "
            "no SQL wildcard (e.g. 'tiers')."
        ),
    ],
    zone: Annotated[
        Literal["SDA", "SDE", "DMD", "SIN", "SIG"] | None,
        Field(description="Schema prefix filter: SDA, SDE, DMD, SIN or SIG. Omitted: every zone."),
    ] = None,
) -> str:
    """Search tables and views by name (300 results at most), grouped by schema.

    `zone` keeps the schemas of one zone (e.g. "DMD" -> DMDSTG, DMDTRG, DMDINT). The $C, $V and
    $CV variants of a view are listed on the line of the view.

    Example: search_objects("flux", zone="SDE")
    """
    params = {"needle": f"%{text.upper()}%"}
    if zone:
        params["zone"] = f"{zone}%"
    sql = SEARCH.format(zone="AND owner LIKE :zone" if zone else "")
    return _report(text, zone, client.fetch(sql, params, max_rows=LIMIT)[1])
