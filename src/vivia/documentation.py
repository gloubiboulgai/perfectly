"""Documentation des chaines ELT : un JSON par chaine dans artifacts/documentation/. Cherchee
par find_operations et find_tables, lue par describe_operation.

L'index est une table SQLite FTS5 en memoire, construite au premier appel et refaite si un
JSON change : accents et casse ignores, `_` separe les mots (`SCORE_RISQUE` contient
`risque`), classement BM25 (un mot rare pese plus qu'un mot courant).

Les valeurs du JSON sont lues quel que soit leur type (`text`) : une liste ecrite en chaine,
ou des objets dans une liste, ne cassent ni l'index ni l'affichage.
"""

import json
import re
import sqlite3
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from vivia.oracle.format import operation_title

DOCS = Path("artifacts/documentation")

# La prose d'abord : a egalite, `snippet` prend la premiere colonne, et une phrase du resume
# dit mieux pourquoi l'operation est sortie qu'un nom de table.
CREATE = """CREATE VIRTUAL TABLE operations USING fts5(
    summary, description, transformations, target, sources, flow,
    tokenize = 'unicode61 remove_diacritics 2')"""
# Poids BM25 dans l'ordre des colonnes : la prose 2, le detail 1, les noms d'objets 3.
# `snippet` : le passage qui a matche, dans la meilleure colonne, mots trouves entre « ».
SEARCH = """SELECT rowid, -bm25(operations, 2.0, 2.0, 1.0, 3.0, 3.0, 3.0),
    snippet(operations, -1, '«', '»', '…', 12)
FROM operations WHERE operations MATCH :query ORDER BY 2 DESC LIMIT :limit"""


class Operation(NamedTuple):
    chain: str
    flow: str
    flow_purpose: str
    operation_nr: int
    description: str
    target: str
    sources: list[str]
    doc: dict  # l'operation telle qu'ecrite dans le JSON

    def title(self) -> str:
        """L'en-tete de get_operation sans la description, souvent un paragraphe :
        `CHAINE.FLUX op N -> `CIBLE``."""
        return operation_title(self.chain, self.flow, self.operation_nr, None, self.target)


class Hit(NamedTuple):
    operation: Operation
    score: float
    extract: str  # le passage qui a matche


def text(value: object) -> str:
    """Une valeur du JSON en texte : chaine telle quelle, liste jointe, le reste en JSON."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(map(text, value))
    return json.dumps(value, ensure_ascii=False)


def search(terms: list[str], limit: int) -> list[Hit]:
    """Les operations qui contiennent un des termes, meilleures d'abord.

    Un terme est un mot ou une expression dont tous les mots doivent apparaitre, dans
    n'importe quel ordre ; un mot trouve aussi ses suites (`operation` trouve `operations`).
    """
    # Chaque mot entre guillemets : la syntaxe FTS5 (OR, NOT, *, :) ne passe jamais du modele.
    words = [re.findall(r"\w+", term) for term in terms]
    query = " OR ".join("(" + " ".join(f'"{w}"*' for w in ws) + ")" for ws in words if ws)
    if not query:
        raise ValueError("Aucun mot a chercher : donner des termes metier (ex. 'score risque').")
    db, found = _index(_files())
    rows = db.execute(SEARCH, {"query": query, "limit": limit}).fetchall()
    return [
        Hit(found[rowid - 1], score, " ".join(extract.split())) for rowid, score, extract in rows
    ]


def operations() -> list[Operation]:
    """Toutes les operations documentees, dans l'ordre des JSON."""
    return _index(_files())[1]


def _files() -> tuple[tuple[Path, float], ...]:
    """Les JSON et leur date : la cle du cache, qui change si un fichier change."""
    files = tuple((path, path.stat().st_mtime) for path in sorted(DOCS.glob("*.json")))
    if not files:
        raise ValueError(f"Documentation absente : deposer les <CHAINE>.json dans {DOCS}/.")
    return files


def _tables(value: object) -> list[str]:
    """Noms de tables, en liste ou dans une chaine separee par des virgules ou des blancs."""
    names = map(text, value) if isinstance(value, list) else re.split(r"[,\s]+", text(value))
    return [n.strip() for n in names if n.strip()]


@lru_cache(maxsize=1)
def _index(files: tuple[tuple[Path, float], ...]) -> tuple[sqlite3.Connection, list[Operation]]:
    found = [
        Operation(
            text(doc.get("name")).upper(),
            text(flow.get("name")).upper(),
            text(flow.get("purpose")),
            int(op["operation_nr"]),
            text(op.get("description")),
            text(op.get("target")),
            _tables(op.get("source_tables")),
            op,
        )
        for doc in (json.loads(path.read_text()) for path, _ in files)
        for flow in doc["flows"]
        for op in flow["operations"]
    ]
    db = sqlite3.connect(":memory:", check_same_thread=False)  # lu par les threads du serveur
    db.execute(CREATE)
    db.executemany(  # rowid implicite : position dans `found`, a partir de 1
        "INSERT INTO operations VALUES (?, ?, ?, ?, ?, ?)",
        [
            (text(o.doc.get("summary")), o.description, text(o.doc.get("key_transformations")),
             o.target, " ".join(o.sources), o.flow)
            for o in found
        ],
    )  # fmt: skip
    return db, found
