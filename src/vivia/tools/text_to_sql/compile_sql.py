"""Verifie qu'une requete SELECT/WITH se compilerait, sans jamais l'executer pour de vrai."""

from typing import Annotated

import oracledb
from pydantic import Field

from vivia.oracle import client
from vivia.oracle import format as fmt
from vivia.oracle.sql_guard import ensure_single_select
from vivia.tools.errors import guarded
from vivia.tools.text_to_sql import queries
from vivia.tools.text_to_sql import templates as sql_templates


@guarded
def compile_sql(
    sql: Annotated[
        str,
        Field(
            description="Une seule instruction SELECT ou WITH a valider (templates #NOM# "
            "acceptes). Jamais executee, seulement compilee."
        ),
    ],
    templates: Annotated[
        dict[str, str] | None,
        Field(
            description="Valeurs pour les templates #NOM# du SQL, ex. {'SCH': 'SDATRG'}. "
            "Un template omis prend un defaut type par son nom (date, nombre ou texte)."
        ),
    ] = None,
) -> str:
    """Valide un SELECT/WITH (templates #NOM# remplaces) sans l'executer ni lire une ligne.

    Renvoie les colonnes produites (nom, type), ou le code ORA-, la ligne/colonne dans le SQL
    d'origine et un extrait de 3 lignes. `templates` : {"NOM": "valeur"} ; les templates omis
    prennent un defaut typé par leur nom (date, nombre ou texte).

    Exemple : compile_sql("SELECT id FROM #SCH#.orders", {"SCH": "SDATRG"})
    """
    ensure_single_select(sql)

    resolved = sql_templates.substitute(sql, templates)
    try:
        columns = client.describe(queries.COMPILE_SQL_PROBE.format(sql=resolved))
    except oracledb.DatabaseError as err:
        return fmt.compile_error(err, resolved)
    return fmt.compile_ok(columns)
