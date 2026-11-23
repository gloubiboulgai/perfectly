"""Verifie l'accessibilite de la base de test (`docker/oracle-test`) pour les tests d'integration.

Lit la meme configuration que `vivia.oracle.client` (`vivia.settings`), avec les defauts du
conteneur `docker/oracle-test/docker-compose.yml` (compte AGENT, lecture seule).
"""

import unittest

import oracledb

from vivia.oracle import client
from vivia.settings import settings

settings.oracle_dsn = settings.oracle_dsn or "localhost:1521/FREEPDB1"
settings.oracle_user = settings.oracle_user or "AGENT"
settings.oracle_password = settings.oracle_password or "Welcome_1"


def require_oracle() -> None:
    """A appeler en premiere ligne de `setUpClass` : skip si la base de test n'est pas joignable."""
    try:
        with client.connection():
            pass
    except oracledb.Error as err:
        raise unittest.SkipTest(f"base de test Oracle injoignable : {err}") from None
