"""Outils MCP. `@tool` marque la fonction d'un module de ce paquet comme outil et rend ses
erreurs en texte ; `vivia.mcp` sert ceux de sa liste `TOOLS`."""

import functools
import logging
from collections.abc import Callable

import oracledb

from vivia.oracle.format import oracle_error
from vivia.oracle.sql_guard import RejectedSQL

log = logging.getLogger(__name__)


def tool[**P](fn: Callable[P, str]) -> Callable[P, str]:
    """Outil MCP : erreurs de `fn` en texte (nom inconnu, SQL refuse, erreur Oracle avec un
    conseil, bug interne) ; l'agent lit le message et corrige sa demande."""

    @functools.wraps(fn)
    def run(*args: P.args, **kwargs: P.kwargs) -> str:
        try:
            return fn(*args, **kwargs)
        except RejectedSQL as err:
            return f"Rejete : {err}"
        except (LookupError, ValueError) as err:
            return f"Erreur : {err}"
        except oracledb.Error as err:
            return oracle_error(err)
        except Exception as err:
            log.exception("outil %s", fn.__name__)
            return (
                f"Erreur interne dans {fn.__name__} ({type(err).__name__} : {err}). "
                "Reformuler la demande ; si elle persiste, prevenir l'administrateur."
            )

    return run
