"""Compare le SQL d'une operation ELT (V_M_OPERATION) a une version optimisee : diff et duree."""

import time
from typing import Annotated

import oracledb
from pydantic import Field

from vivia.oracle import client, framework
from vivia.oracle import format as fmt
from vivia.oracle.sql_guard import RejectedSQL, ensure_single_select
from vivia.tools.errors import guarded
from vivia.tools.text_to_sql import queries
from vivia.tools.text_to_sql import templates as sql_templates

_DEFAULT_MAX_SECONDS = client.CALL_TIMEOUT_MS / 1000


class OperationNotFound(LookupError):
    def __init__(self, flux: str, operation: int) -> None:
        super().__init__(
            f"operation introuvable : flux={flux}, operation_nr={operation}. "
            "Utiliser search_operations pour la retrouver."
        )


class AmbiguousOperation(LookupError):
    def __init__(self, flux: str, operation: int, chaines: list[str]) -> None:
        super().__init__(
            f"flux={flux}, operation_nr={operation} existe dans plusieurs chaines "
            f"({', '.join(chaines)}) : preciser `chaine`."
        )


def _lookup_operation(flux: str, operation: int, chaine: str | None) -> str:
    """SQL de l'operation `operation` du flux, dans V_M_OPERATION (operation_nr unique par flux)."""
    params = {"flux": flux.strip().upper(), "nr": operation}
    if chaine:
        params["chaine"] = chaine.strip().upper()
    sql = queries.OPERATION_SQL.format(
        source=framework.union(
            framework.OPERATIONS,
            "chain_name, flow_name, operation_nr, operation, validity_end_date",
        ),
        chaine="AND chain_name = :chaine" if chaine else "",
    )
    _, rows = client.fetch(sql, params)
    if not rows:
        raise OperationNotFound(flux, operation)
    if len(rows) > 1:
        raise AmbiguousOperation(flux, operation, [r[0] for r in rows])
    return rows[0][-1]


def _is_timeout(err: oracledb.DatabaseError) -> bool:
    (error,) = err.args
    return "DPY-4024" in (getattr(error, "full_code", "") or str(error))


def _probe(sql: str, max_seconds: float) -> tuple[int, int, float]:
    """Execute `sql` en entier (compte + somme de controle), sans rapatrier une seule ligne."""
    probe_sql = queries.COMPARE_SQL_PROBE.format(sql=sql)
    start = time.perf_counter()
    _, rows = client.fetch(probe_sql, max_rows=1, max_seconds=max_seconds)
    duree = time.perf_counter() - start
    n, checksum = rows[0]
    return n or 0, checksum or 0, duree


@guarded
def compare_sql(
    flux: Annotated[
        str, Field(description="Nom du flux ELT (V_M_OPERATION) dont on compare le SQL d'origine.")
    ],
    operation: Annotated[
        int, Field(description="Numero de l'operation (operation_nr) dans le flux.")
    ],
    sql_optimise: Annotated[
        str,
        Field(
            description="Version optimisee du SQL a comparer a l'original (compte de lignes, "
            "somme de controle et duree de chaque version)."
        ),
    ],
    templates: Annotated[
        dict[str, str] | None,
        Field(description="Valeurs pour les templates #NOM# communs aux deux versions du SQL."),
    ] = None,
    max_seconds: Annotated[
        float,
        Field(
            description="Delai maximal en secondes accorde a l'execution de chaque version "
            "avant timeout.",
            gt=0,
        ),
    ] = _DEFAULT_MAX_SECONDS,
    chaine: Annotated[
        str | None,
        Field(description="Chaine du flux, si le meme flux existe dans plusieurs chaines."),
    ] = None,
) -> str:
    """Compare le SQL d'une operation ELT (V_M_OPERATION) a une version optimisee.

    Retrouve le SQL d'origine via `flux` + `operation` (= operation_nr), substitue les templates
    `#NOM#` sur les deux versions (comme `compile_sql`), puis execute chacune en entier (compte +
    somme de controle, sans rapatrier les lignes) pour comparer resultat et duree.

    `max_seconds` borne chaque execution (defaut : ORACLE_CALL_TIMEOUT_MS). Pour une operation
    sciemment longue (ex. 40 min) : itérer avec le defaut sur une version du SQL temporairement
    filtree/reduite, puis ne rappeler qu'une fois avec un `max_seconds` eleve, sans filtre, pour
    la mesure reelle avant de conclure.

    Exemple : compare_sql("TIERS", 1, "SELECT * FROM SDATRG.TIERS WHERE ...")
    """
    ensure_single_select(sql_optimise)
    sql_original = _lookup_operation(flux, operation, chaine)

    try:
        ensure_single_select(sql_original)
    except RejectedSQL as err:
        return f"Erreur : SQL d'origine invalide (M_OPERATION) : {err}"

    resolved_new = sql_templates.substitute(sql_optimise, templates)
    resolved_old = sql_templates.substitute(sql_original, templates)

    try:
        n_new, checksum_new, duree_new = _probe(resolved_new, max_seconds)
    except oracledb.DatabaseError as err:
        if _is_timeout(err):
            return fmt.compare_sql_timeout(max_seconds, nouveau=True)
        return fmt.compile_error(err, resolved_new)

    try:
        n_old, checksum_old, duree_old = _probe(resolved_old, max_seconds)
    except oracledb.DatabaseError as err:
        if _is_timeout(err):
            return fmt.compare_sql_timeout(max_seconds, nouveau=False)
        return fmt.compile_error(err, resolved_old)

    return fmt.compare_sql_report(n_old, checksum_old, duree_old, n_new, checksum_new, duree_new)
