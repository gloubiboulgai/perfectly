import re
from typing import Annotated, Literal

from pydantic import Field

from vivia.oracle import client
from vivia.oracle.framework import base_name
from vivia.oracle.identifiers import DATA_OBJECTS
from vivia.tools import tool

LIMIT = 300

# --- queries ---

SEARCH = f"""
    SELECT owner, object_name, base FROM ({DATA_OBJECTS})
    WHERE base LIKE :needle {{zone}}
    ORDER BY base, owner, object_name
"""

_VARIANT = re.compile(r"\$(C|V|CV)$")

# --- format ---


def _names(names: set[str]) -> str:
    """V_X, V_X$C, V_X$CV -> « V_X, $C, $CV »."""
    first, *others = sorted(names, key=lambda n: (len(n), n))
    root = _VARIANT.sub("", first)
    return ", ".join(
        [first, *(n.removeprefix(root) if _VARIANT.sub("", n) == root else n for n in others)]
    )


def _report(text: str, zone: str | None, rows: list[tuple]) -> str:
    if not rows:
        return f"Aucun resultat pour « {text} »" + (f" en zone {zone}" if zone else "")
    found: dict[str, dict[str, dict[str, set[str]]]] = {}  # {zone: {nom commun: {schema: {noms}}}}
    for owner, name, base in rows:
        found.setdefault(owner[:3], {}).setdefault(base, {}).setdefault(owner, set()).add(name)
    lines = []
    for prefix in sorted(found):
        lines += ["", f"## {prefix}"]
        for base, owners in found[prefix].items():
            places = [
                owner if owners[owner] == {base} else f"{owner} {_names(owners[owner])}"
                for owner in sorted(owners, key=lambda o: (o.endswith("INT"), o))  # tables d'abord
            ]
            lines.append(f"{base} : {' ; '.join(places)}")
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
    """Search tables and interface views by name (300 results at most), grouped by zone.

    A table X and its views V_X, V_X$C, $V, $CV (in *INT) share one line, found by any of these
    names. `zone` keeps the schemas of one zone (e.g. "DMD" -> DMDSTG, DMDTRG, DMDINT).

    Example: search_objects("flux", zone="SDE")
    """
    params = {"needle": f"%{base_name(text)}%"}
    if zone:
        params["zone"] = f"{zone}%"
    sql = SEARCH.format(zone="AND owner LIKE :zone" if zone else "")
    return _report(text, zone, client.fetch(sql, params, max_rows=LIMIT)[1])
