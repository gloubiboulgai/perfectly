"""Connexion Oracle en lecture seule, une connexion par appel.

Identifiants dans `vivia.settings`. Le compte est suppose lecture seule : jamais de DDL/DML ici.
"""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

import oracledb

from vivia.settings import settings

# Un CLOB (ex. M_OPERATION.SQL_TEXT) revient en str, comme un VARCHAR2.
oracledb.defaults.fetch_lobs = False

CALL_TIMEOUT_MS = 30_000
MAX_ROWS = 500


@contextmanager
def connection(max_seconds: float | None = None) -> Generator[oracledb.Connection]:
    """Une connexion par appel : ces outils servent un agent a la fois, pas un pool partage.

    `max_seconds` remplace `CALL_TIMEOUT_MS` pour cet appel precis (ex. mesurer
    sciemment une operation longue plutot que la couper au bout de 30s par defaut).
    """
    conn = oracledb.connect(
        dsn=settings.oracle_dsn, user=settings.oracle_user, password=settings.oracle_password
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
