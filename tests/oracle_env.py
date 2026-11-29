"""Verifie l'accessibilite de la base de test (`docker/oracle-test`) pour les tests d'integration.

Lit la meme configuration que `vivia.oracle.client` (`vivia.settings`), avec les defauts du
conteneur `docker/oracle-test/docker-compose.yml` (compte AGENT, lecture seule).
"""

import unittest

import oracledb

from vivia.oracle import client, framework
from vivia.settings import settings

settings.oracle_dsn = settings.oracle_dsn or "localhost:1521/FREEPDB1"
settings.oracle_user = settings.oracle_user or "AGENT"
settings.oracle_password = settings.oracle_password or "Welcome_1"

# Les vues du framework : sans elles, aucun test d'integration n'a de sens.
VIEWS = (framework.OPERATIONS, framework.TRAC_DATA, framework.FLOW_DATA)
RECREER = "docker compose -f docker/oracle-test/docker-compose.yml down -v, puis up -d"


def require_oracle() -> None:
    """A appeler en premiere ligne de `setUpClass` : skip si la base de test n'est pas utilisable.

    Joignable ne suffit pas : Oracle ne rejoue `init.sql` que sur un volume neuf, donc une base
    creee avant un ajout au script tourne sans l'objet attendu. Le dire ici evite des echecs
    disperses qui ressemblent a une regression du code.
    """
    try:
        with client.connection():
            pass
    except oracledb.Error as err:
        raise unittest.SkipTest(f"base de test Oracle injoignable : {err}") from None
    try:
        for view in VIEWS:
            framework.columns_of(view)
    except LookupError as err:
        raise unittest.SkipTest(
            f"base de test incomplete ({err}) alors que docker/oracle-test/init.sql la cree : "
            f"recreer le volume, puis relancer -- {RECREER}"
        ) from None
