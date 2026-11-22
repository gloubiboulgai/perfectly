"""SQL des operations ELT d'un flux, tel qu'execute par le framework (templates #NOM# compris)."""

from typing import Annotated, Any

from pydantic import Field

from vivia.oracle import client, framework
from vivia.oracle import format as fmt
from vivia.tools.errors import guarded
from vivia.tools.explore import queries

_MAX_OPERATIONS = 1000


@guarded
def get_operation(
    flux: Annotated[str, Field(description="Nom du flux (ex. 'P_TIERS').")],
    operation_nr: Annotated[
        int | None,
        Field(description="Numero de l'operation dans le flux. Omis = toutes, dans l'ordre."),
    ] = None,
    chaine: Annotated[
        str | None,
        Field(description="Chaine du flux, si le meme nom de flux existe dans plusieurs chaines."),
    ] = None,
) -> str:
    """SQL complet des operations d'un flux (ou d'une seule), avec table cible et description.

    200 000 caracteres au plus : au-dela, un flux entier est refuse (rappeler avec
    `operation_nr`) et une operation seule est tronquee, avec un avertissement.

    Exemple : get_operation("P_TIERS"), ou get_operation("P_FLUX", operation_nr=2)
    """
    where = ["flow_name = :flux"]
    params: dict[str, Any] = {"flux": flux.strip().upper()}
    if operation_nr is not None:
        where.append("operation_nr = :nr")
        params["nr"] = operation_nr
    if chaine:
        where.append("chain_name = :chaine")
        params["chaine"] = chaine.strip().upper()

    sql = queries.OPERATIONS_SQL.format(
        source=framework.union(framework.OPERATIONS, queries.OPERATION_SOURCE),
        where=" AND ".join(where),
    )
    _, rows = client.fetch(sql, params, max_rows=_MAX_OPERATIONS)
    return fmt.operations_sql(flux, rows)
