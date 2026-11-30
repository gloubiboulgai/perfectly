"""Documentation des chaines ELT : un JSON par chaine dans artifacts/documentation/, cherche en
plein texte par find_operations et find_tables.

L'index est une table SQLite FTS5 en memoire, construite a la premiere recherche et refaite si
un JSON change : accents et casse ignores, `_` separe les mots (`SCORE_RISQUE` contient
`risque`), classement BM25 (un mot rare pese plus qu'un mot courant).
"""

import json
import re
import sqlite3
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

DOCS = Path("artifacts/documentation")

CREATE = """CREATE VIRTUAL TABLE operations USING fts5(
    target, sources, flow, summary, description, transformations,
    tokenize = 'unicode61 remove_diacritics 2')"""
# Poids BM25 dans l'ordre des colonnes : les noms d'objets, puis la prose, puis le detail.
SEARCH = """SELECT rowid, -bm25(operations, 3.0, 3.0, 3.0, 2.0, 2.0, 1.0) FROM operations
WHERE operations MATCH :query ORDER BY 2 DESC LIMIT :limit"""


class Operation(NamedTuple):
    chain: str
    flow: str
    operation_nr: int
    description: str
    sources: tuple[str, ...]
    target: str
    summary: str
    transformations: tuple[str, ...]


def search(terms: list[str], limit: int) -> list[tuple[Operation, float]]:
    """(operation, score) des operations qui contiennent un des termes, meilleures d'abord.

    Un terme est un mot ou une expression dont tous les mots doivent apparaitre, dans
    n'importe quel ordre ; un mot trouve aussi ses suites (`operation` trouve `operations`).
    """
    # Chaque mot entre guillemets : la syntaxe FTS5 (OR, NOT, *, :) ne passe jamais du modele.
    words = [re.findall(r"\w+", term) for term in terms]
    query = " OR ".join("(" + " ".join(f'"{w}"*' for w in ws) + ")" for ws in words if ws)
    if not query:
        raise ValueError("Aucun mot a chercher : donner des termes metier (ex. 'score risque').")
    files = tuple((path, path.stat().st_mtime) for path in sorted(DOCS.glob("*.json")))
    if not files:
        raise ValueError(f"Documentation absente : deposer les <CHAINE>.json dans {DOCS}/.")
    db, operations = _index(files)
    rows = db.execute(SEARCH, {"query": query, "limit": limit}).fetchall()
    return [(operations[rowid - 1], score) for rowid, score in rows]


@lru_cache(maxsize=1)
def _index(files: tuple[tuple[Path, float], ...]) -> tuple[sqlite3.Connection, list[Operation]]:
    operations = [
        Operation(
            doc["name"],
            flow["name"],
            op["operation_nr"],
            op["description"],
            tuple(op["source_tables"]),
            op["target"],
            op["summary"],
            tuple(op["key_transformations"]),
        )
        for doc in (json.loads(path.read_text()) for path, _ in files)
        for flow in doc["flows"]
        for op in flow["operations"]
    ]
    db = sqlite3.connect(":memory:", check_same_thread=False)  # lu par les threads du serveur
    db.execute(CREATE)
    db.executemany(  # rowid implicite : position dans `operations`, a partir de 1
        "INSERT INTO operations VALUES (?, ?, ?, ?, ?, ?)",
        [
            (o.target, " ".join(o.sources), o.flow, o.summary, o.description,
             "\n".join(o.transformations))
            for o in operations
        ],
    )  # fmt: skip
    return db, operations
