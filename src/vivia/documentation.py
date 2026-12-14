"""Documentation des chaines ELT : un JSON par chaine dans artifacts/documentation/. Cherchee
par find_operations et find_tables, lue par describe_operation et describe_table.

Un JSON : `chain_name`, `flows` (objet, un flux par nom : `purpose`, `operation_sequence`,
`data_lineage`, `key_patterns`, `operation_docs`), `chain_doc`. Une operation de `operation_docs` :
`operation_nr`, `description`, `target_table` (sans schema), `source_tables`,
`transformation_summary`, `key_transformations`, `table_description`, `columns_description`.
Tout autre champ est montre tel quel par describe_operation.

L'index est une table SQLite FTS5 en memoire, construite au premier appel et refaite si un
JSON change : accents et casse ignores, `_` separe les mots (`SCORE_RISQUE` contient
`risque`), classement BM25 (un mot rare pese plus qu'un mot courant).

Les valeurs du JSON sont lues quel que soit leur type (`text`) : une liste ecrite en chaine,
ou des objets dans une liste, ne cassent ni l'index ni l'affichage.
"""

import json
import re
import sqlite3
import threading
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from vivia.oracle.format import operation_title

DOCS = Path("artifacts/documentation")

CREATE = """CREATE VIRTUAL TABLE operations USING fts5(
    target, sources, flow, summary, description, transformations,
    tokenize = 'unicode61 remove_diacritics 2')"""
# Poids BM25 dans l'ordre des colonnes : les noms d'objets, puis la prose, puis le detail.
# `snippet` : le passage qui a matche, dans la meilleure colonne, mots trouves entre « ».
SEARCH = """SELECT rowid, -bm25(operations, 3.0, 3.0, 3.0, 2.0, 2.0, 1.0),
    snippet(operations, -1, '«', '»', '…', 12)
FROM operations WHERE operations MATCH :query ORDER BY 2 DESC LIMIT :limit"""


class Operation(NamedTuple):
    chain: str
    flow: str
    operation_nr: int
    description: str
    target: str  # la table cible, sans schema
    sources: list[str]
    doc: dict  # l'operation telle qu'ecrite dans le JSON
    flow_doc: dict  # son flux, sans `operation_docs`

    def title(self) -> str:
        """Le meme en-tete que get_operation : `CHAINE.FLUX op N -> `CIBLE` — description`."""
        return operation_title(
            self.chain, self.flow, self.operation_nr, self.description, self.target
        )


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


def pairs(value: object) -> list[str]:
    """Un objet du JSON (`columns_description`) en lignes `cle : valeur` ; le reste en texte."""
    if isinstance(value, dict):
        return [f"{key} : {text(v)}" for key, v in value.items()]
    return [text(value)] if value else []


def search(terms: list[str], limit: int) -> list[Hit]:
    """Les operations qui contiennent un des termes, meilleures d'abord.

    Un terme est un mot ou une expression dont tous les mots doivent apparaitre, dans
    n'importe quel ordre ; un mot trouve aussi ses suites (`operation` trouve `operations`).
    """
    # Chaque mot entre guillemets : la syntaxe FTS5 (OR, NOT, *, :) ne passe jamais du modele.
    words = [re.findall(r"\w+", term) for term in terms]  # NOSONAR
    query = " OR ".join("(" + " ".join(f'"{w}"*' for w in ws) + ")" for ws in words if ws)
    if not query:
        raise ValueError("Aucun mot a chercher : donner des termes metier (ex. 'score risque').")
    db, found = _load()
    rows = db.execute(SEARCH, {"query": query, "limit": limit}).fetchall()
    return [
        Hit(found[rowid - 1], score, " ".join(extract.split())) for rowid, score, extract in rows
    ]


def operations() -> list[Operation]:
    """Toutes les operations documentees, dans l'ordre des JSON."""
    return _load()[1]


_building = threading.Lock()


def _load() -> tuple[sqlite3.Connection, list[Operation]]:
    """L'index a jour. Un seul thread le construit : des appels simultanes a froid (demarrage,
    JSON change) le construisaient chacun, et attendaient tous ~15 fois plus longtemps."""
    files = _files()
    with _building:
        return _index(files)


def _files() -> tuple[tuple[Path, float], ...]:
    """Les JSON et leur date : la cle du cache, qui change si un fichier change."""
    files = tuple((path, path.stat().st_mtime) for path in sorted(DOCS.glob("*.json")))
    if not files:
        raise ValueError(f"Documentation absente : deposer les <CHAINE>.json dans {DOCS}/.")
    return files


def _tables(value: object) -> list[str]:
    """Noms de tables, en liste ou dans une chaine separee par des virgules ou des blancs."""
    names = map(text, value) if isinstance(value, list) else text(value).replace(",", " ").split()
    return [n.strip() for n in names if n.strip()]


def _read(path: Path) -> list[Operation]:
    """Les operations d'un JSON, le flux nomme par sa cle dans `flows`. Un fichier mal forme est
    nomme, avec la forme attendue : sinon l'erreur (`string indices must be integers`) ne dit
    pas lequel corriger."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        return [
            Operation(
                text(doc["chain_name"]).upper(),
                name.upper(),
                int(op["operation_nr"]),
                text(op.get("description")),
                text(op.get("target_table")),
                _tables(op.get("source_tables")),
                op,
                {k: v for k, v in flow.items() if k != "operation_docs"},
            )
            for name, flow in doc["flows"].items()
            for op in flow["operation_docs"]
        ]
    except (ValueError, LookupError, TypeError, AttributeError) as err:
        raise ValueError(
            f"Documentation illisible : {path} ({type(err).__name__} : {err}). Forme attendue : "
            '{"chain_name": ..., "flows": {"<FLUX>": {"operation_docs": [{"operation_nr": 1, '
            "...}]}}}. Prevenir l'administrateur."
        ) from err


@lru_cache(maxsize=1)
def _index(files: tuple[tuple[Path, float], ...]) -> tuple[sqlite3.Connection, list[Operation]]:
    found = [op for path, _ in files for op in _read(path)]
    db = sqlite3.connect(":memory:", check_same_thread=False)  # lu par les threads du serveur
    db.execute(CREATE)
    db.executemany(  # rowid implicite : position dans `found`, a partir de 1
        "INSERT INTO operations VALUES (?, ?, ?, ?, ?, ?)",
        [
            (o.target, " ".join(o.sources), o.flow,
             text([o.doc.get("transformation_summary"), o.doc.get("table_description")]),
             o.description,
             text([o.doc.get("key_transformations"), *pairs(o.doc.get("columns_description"))]))
            for o in found
        ],
    )  # fmt: skip
    return db, found
