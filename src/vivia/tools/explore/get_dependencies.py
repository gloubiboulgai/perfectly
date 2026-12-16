from typing import Annotated, Literal

from pydantic import Field

from vivia.display import Display
from vivia.lineage import tables
from vivia.oracle import client, framework
from vivia.tools import tool

# --- queries ---

# Liens declares (le flux porte le nom de sa table), avec la zone de chaque bout : une table
# finale n'est jamais source, sa zone vient de target_application_code. V_M_TRAC_DATA_ALL n'a
# pas de validity_end_date : aucun filtre de validite. Tout le lignage declare est lu d'un coup
# puis parcouru en memoire : un seul aller-retour, cycles compris.
# shortcut: tout V_M_TRAC_DATA en memoire a chaque appel ; passer a un parcours par niveau en
# SQL si la vue depasse MAX_EDGES liens.
EDGES = "SELECT DISTINCT * FROM ({source})"
COLUMNS = "source_application_code, source_name, target_application_code, target_name, chain_name"
MAX_EDGES = 200_000

# --- tool ---


@tool
def get_dependencies(
    table: Annotated[str, Field(description="Table name without schema (e.g. 'P_FLUX').")],
    direction: Annotated[
        Literal["up", "down"],
        Field(description="'up': every table it is loaded from; 'down': every table it feeds."),
    ] = "up",
    zoom: Annotated[
        str | None,
        Field(
            description="Chain whose links are kept, to detail a lineage too large to list "
            "(e.g. 'DMD_LOAD')."
        ),
    ] = None,
) -> Display:
    """List the whole table-level lineage of `table` declared in V_M_TRAC_DATA, level by level.

    'up' follows its sources up to the origins, 'down' the tables it feeds down to the last
    ones. A lineage too large is summarized by chain: zoom on one.

    Example: get_dependencies("F_OPERATION", direction="down")
    """
    sql = EDGES.format(source=framework.select(framework.TRAC_DATA, COLUMNS))
    rows = client.fetch(sql, max_rows=MAX_EDGES)[1]
    zones = {name: zone for row in rows for zone, name in (row[:2], row[2:4]) if zone}
    origin = "V_M_TRAC_DATA"
    if len(rows) == MAX_EDGES:
        origin += f" (lue jusqu'a {MAX_EDGES} liens : peut-etre incomplet)"
    links = [(s, t, chain, f"flux {t} (chaine {chain})") for _, s, _, t, chain in rows]
    return tables.report(table.strip().upper(), links, zones, direction == "up", origin, zoom)
