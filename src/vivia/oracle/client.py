"""Connexion Oracle en lecture seule, une connexion par appel.

La configuration vient de `vivia.settings` : `ORACLE_DSN`, `ORACLE_USER`, `ORACLE_PASSWORD`
(obligatoires pour se connecter), `ORACLE_CALL_TIMEOUT_MS` et `ORACLE_MAX_ROWS` (optionnels).
Le compte est suppose lecture seule (SELECT) ; ce module n'execute jamais de DDL/DML.
"""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

import oracledb

from vivia.settings import get_settings

# Un CLOB (ex. M_OPERATION.SQL_TEXT) revient en str, comme un VARCHAR2.
oracledb.defaults.fetch_lobs = False

CALL_TIMEOUT_MS = get_settings().oracle_call_timeout_ms
MAX_ROWS = get_settings().oracle_max_rows


@contextmanager
def connection(max_seconds: float | None = None) -> Generator[oracledb.Connection]:
    """Une connexion par appel : ces outils servent un agent a la fois, pas un pool partage.

    `max_seconds` remplace `ORACLE_CALL_TIMEOUT_MS` pour cet appel precis (ex. mesurer
    sciemment une operation longue plutot que la couper au bout de 30s par defaut).
    """
    s = get_settings()
    if not (s.oracle_dsn and s.oracle_user and s.oracle_password.get_secret_value()):
        raise ValueError("ORACLE_DSN, ORACLE_USER et ORACLE_PASSWORD doivent etre definis (.env).")
    conn = oracledb.connect(
        dsn=s.oracle_dsn, user=s.oracle_user, password=s.oracle_password.get_secret_value()
    )
    conn.call_timeout = int(max_seconds * 1000) if max_seconds is not None else CALL_TIMEOUT_MS
    try:
        yield conn
    finally:
        conn.close()


def fetch(
    sql: str,
    params: dict[str, Any] | None = None,
    max_rows: int = MAX_ROWS,
    max_seconds: float | None = None,
) -> tuple[list[str], list[tuple]]:
    """Execute un SELECT deja valide ; renvoie (colonnes, lignes), plafonne a `max_rows`.

    `max_seconds` : voir `connection`.
    """
    with connection(max_seconds) as conn, conn.cursor() as cursor:
        cursor.execute(sql, params or {})
        # `description` ne vaut None que hors SELECT ; ce module n'execute que des SELECT.
        columns = [d.name for d in cursor.description or ()]
        return columns, cursor.fetchmany(max_rows)


def describe(sql: str, params: dict[str, Any] | None = None) -> list[tuple[str, str]]:
    """Execute `sql` sans tirer de ligne ; renvoie (nom, type) de chaque colonne produite.

    Sert a valider une requete (tables/colonnes/types) sans jamais lire de donnees :
    l'appelant est responsable de bloquer les lignes en amont (ex. `WHERE 1 = 0`).
    """
    with connection() as conn, conn.cursor() as cursor:
        cursor.execute(sql, params or {})
        return [
            (d.name, d.type_code.name.removeprefix("DB_TYPE_")) for d in cursor.description or ()
        ]
