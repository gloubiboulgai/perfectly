"""Le journal d'une campagne, au fil de l'eau : chaque appel au LLM (taille de la requete, statut,
duree, tokens ; pour une erreur, la reponse du serveur), chaque appel d'outil, chaque verdict.

A l'ecran a partir d'INFO ; dans `artifacts/bench/logs/<horodatage>.log.json`, tout, une ligne
JSON par evenement, ecrite aussitot : une campagne arretee garde son journal jusqu'a l'erreur.
Chaque ligne dit ou elle a ete ecrite (`context` : le run, la question, l'essai, le role --
candidat, sous-agent ou juge -- et l'etape de la boucle d'outils) : une 503 se rattache a l'appel
qui l'a recue et a ce qui l'a precedee.
"""

import json
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path

WHERE: ContextVar[dict] = ContextVar("where")  # remplace, jamais modifie ; {} hors contexte
# Les attributs de tout enregistrement : le reste vient de `extra`.
STANDARD = {*vars(logging.makeLogRecord({})), "message", "asctime"}


@contextmanager
def context(**fields: object) -> Iterator[None]:
    """`fields` sur chaque ligne journalisee dans le bloc, avec ceux des blocs englobants."""
    token = WHERE.set(WHERE.get({}) | fields)
    try:
        yield
    finally:
        WHERE.reset(token)


class Json(logging.Formatter):
    """Une ligne JSON : l'heure, le niveau, le module, le message, le contexte, les champs passes
    en `extra`, et la trace d'une exception."""

    def format(self, record: logging.LogRecord) -> str:
        line = {
            "t": datetime.fromtimestamp(record.created).isoformat(timespec="milliseconds"),
            "niveau": record.levelname,
            "source": record.name,
            "message": record.getMessage(),
            **WHERE.get({}),
            **{k: v for k, v in vars(record).items() if k not in STANDARD},
        }
        if record.exc_info:
            line["trace"] = self.formatException(record.exc_info)
        return json.dumps(line, ensure_ascii=False, default=str)


class Console(logging.Formatter):
    """L'heure, le role et l'etape, le message. Pas de trace : le fichier la garde, et Python
    l'affiche deja quand l'erreur arrete la campagne."""

    def format(self, record: logging.LogRecord) -> str:
        where = WHERE.get({})
        role = " ".join(str(where[k]) for k in ("role", "etape") if k in where)
        return f"{self.formatTime(record, '%H:%M:%S')}  {role:13} {record.getMessage()}"


def start(path: Path) -> None:
    """Le journal de `vivia` : a l'ecran a partir d'INFO, dans `path` tout, DEBUG compris. Les
    bibliotheques (httpx, fastmcp...) n'y ecrivent que leurs avertissements."""
    path.parent.mkdir(parents=True, exist_ok=True)
    console = logging.StreamHandler(sys.stdout)  # la sortie des `print` : l'ordre est garde
    console.setLevel(logging.INFO)
    console.setFormatter(Console())
    file = logging.FileHandler(path, encoding="utf-8")
    file.setFormatter(Json())
    for handler in (console, file):
        logging.getLogger().addHandler(handler)
    logging.getLogger("vivia").setLevel(logging.DEBUG)
