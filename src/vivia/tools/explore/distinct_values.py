"""Valeurs distinctes d'une colonne : evite qu'un filtre devine une casse/orthographe fausse."""

from typing import Annotated

from pydantic import Field

from vivia.oracle import client
from vivia.oracle import format as fmt
from vivia.oracle.identifiers import ensure_identifier, resolve
from vivia.tools.errors import guarded
from vivia.tools.explore import queries

LIMIT = 25


@guarded
def distinct_values(
    table: Annotated[
        str, Field(description="Table ou vue source, 'SCHEMA.NOM' ou nom seul si non ambigu.")
    ],
    colonne: Annotated[
        str,
        Field(description="Colonne dont on liste les valeurs distinctes (ex. 'type_mouvement')."),
    ],
) -> str:
    """Liste les valeurs distinctes d'une colonne (ex. un statut, un type), triees.

    Exemple : distinct_values("SDATRG.MOUVEMENT", "type_mouvement")
    """
    obj = resolve(table)
    col = ensure_identifier(colonne)

    sql = queries.DISTINCT_VALUES.format(col=col, obj=obj, limit=LIMIT)
    _, rows = client.fetch(sql, max_rows=LIMIT)
    return fmt.distinct_values_report(col, rows, LIMIT)
