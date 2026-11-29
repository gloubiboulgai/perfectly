from typing import Annotated, Literal

from pydantic import Field

from vivia.oracle import client
from vivia.oracle.format import truncate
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

# --- format ---


def _views(owner: str, names: list[str]) -> str:
    """Vues d'une table, le schema ecrit une fois : `DMDINT.V_D_TIERS, V_D_TIERS$C`.

    Chaque nom reste entier : `$C` seul ne dirait pas si la vue sans suffixe existe.
    """
    first, *others = sorted(names, key=lambda n: (len(n), n))  # la vue nue porte le schema
    return ", ".join([f"{owner}.{first}", *others])


def _report(text: str, zone: str | None, rows: list[tuple]) -> str:
    """Une ligne par table : l'objet qui porte les donnees, puis les vues qui l'exposent.

    Les objets d'un `*INT` sont les vues d'interface de la table de meme nom commun (`base`) ;
    quand aucune table n'a ete trouvee, elles sont seules sur leur ligne.
    """
    where = f" en zone {zone}" if zone else ""
    if not rows:
        return f"Aucun resultat pour « {text} »{where}. Essayer un fragment plus court."
    # Une table logique est (zone, nom commun) : le meme nom dans deux zones fait deux lignes.
    # Les vues d'une ligne sont donc toutes dans le seul `*INT` de sa zone.
    tables: dict[tuple[str, str], list[str]] = {}  # -> objets porteurs (le `*STG`, le `*TRG`)
    views: dict[tuple[str, str], list[str]] = {}  # -> noms des vues du `*INT`
    for owner, name, base in rows:
        key = (owner[:3], base)
        if owner.endswith("INT"):
            views.setdefault(key, []).append(name)
        else:
            tables.setdefault(key, []).append(f"{owner}.{name}")
    lines = []
    for key in sorted(tables.keys() | views.keys()):
        exposed = _views(f"{key[0]}INT", views[key]) if key in views else ""
        porteurs = ", ".join(sorted(tables.get(key, [])))
        lines.append(
            f"- {porteurs} — vues : {exposed}"
            if porteurs and exposed
            else f"- {porteurs or exposed}"
        )
    head = (
        f"{len(lines)} table{'s' if len(lines) > 1 else ''} pour « {text} »{where} "
        "(dans une liste de vues, le schema est ecrit une fois) :"
    )
    if len(rows) >= LIMIT:
        lines.append(f"\n… limite a {LIMIT} resultats, preciser `zone` ou le texte.")
    return truncate("\n".join([head, "", *lines]))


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
    """Search tables and interface views by name (300 results at most), one line per table.

    A table X and the views V_X, V_X$C, $V, $CV of a *INT schema that expose it share one line,
    found by any of these names. `zone` keeps the schemas of one zone (e.g. "DMD" -> DMDSTG,
    DMDTRG, DMDINT).

    Example: search_objects("flux", zone="SDE")
    """
    params = {"needle": f"%{base_name(text)}%"}
    if zone:
        params["zone"] = f"{zone}%"
    sql = SEARCH.format(zone="AND owner LIKE :zone" if zone else "")
    return _report(text, zone, client.fetch(sql, params, max_rows=LIMIT)[1])
