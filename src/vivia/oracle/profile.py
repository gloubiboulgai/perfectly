"""Profil d'une table ou vue calcule a la main sur un echantillon : les statistiques Oracle
(NUM_ROWS, ALL_TAB_COL_STATISTICS) sont vides sur ces tables.

Une seule requete lit l'echantillon (MAX_ROWS lignes au plus) ; nulls, valeurs distinctes,
bornes et valeurs frequentes sont calcules ici. La table n'est jamais comptee en entier : sur
une grosse table ou une vue, un COUNT(*) coute plus que tout le reste.
"""

from collections import Counter
from datetime import date
from functools import lru_cache

import oracledb

from vivia.oracle import client

MAX_ROWS = 5_000  # lignes lues au plus pour le profil
SAMPLE = "SELECT {cols} FROM {obj} SAMPLE BLOCK (1) SEED (42) FETCH FIRST {n} ROWS ONLY"
FIRST = "SELECT {cols} FROM {obj} FETCH FIRST {n} ROWS ONLY"
MIN_SAMPLE = 500  # en dessous, l'echantillon par blocs est maigre : on lit le debut de la table
PERCENT = 100  # SAMPLE BLOCK (1) : une ligne de l'echantillon vaut ~100 lignes de la table
MAX_VALUES = 30  # au plus 30 valeurs distinctes : une colonne de codes, dont on liste les valeurs
TIMEOUT = 10  # secondes par requete

# Valeurs « bouchon » mises a la place d'un NULL (a completer avec celles de la banque).
SENTINELS = {"N/A", "NA", "ND", "N.D.", "NULL", "INCONNU", "UNKNOWN", "-", "?", "-1"}

_NUMBER = {"NUMBER", "FLOAT", "INTEGER", "BINARY_FLOAT", "BINARY_DOUBLE"}
_TEXT = {"VARCHAR2", "NVARCHAR2", "CHAR", "NCHAR", "RAW"}


def kind(data_type: str) -> str | None:
    """num, date ou text ; None pour les types non profilables (LOB, XMLTYPE, objets...)."""
    if data_type in _NUMBER:
        return "num"
    if data_type == "DATE" or data_type.startswith("TIMESTAMP"):
        return "date"
    return "text" if data_type in _TEXT else None


def stats(values: list, k: str) -> dict:
    """Les mesures d'une colonne. `x`, `y` : nombres negatifs (num) ; dates en 9999 et
    <= 1900-01-01 (date)."""
    present = [v for v in values if v is not None]
    counts = Counter(present)
    if k == "num":
        x, y = sum(v < 0 for v in present), 0
    elif k == "date":
        x = sum(v.year == 9999 for v in present)
        y = sum(v.date() <= date(1900, 1, 1) for v in present)
    else:
        x = y = 0
    frequent = counts.most_common(5) if len(counts) <= MAX_VALUES and k != "date" else []
    return {
        "kind": k, "non_null": len(present), "distinct": len(counts),
        "min": min(present, default=None), "max": max(present, default=None),
        "x": x, "y": y, "values": frequent,
    }  # fmt: skip


def profile(owner: str, name: str, columns: tuple[tuple[str, str], ...]) -> dict | None:
    """{rows, sampled, total, total_kind, columns} ; None si aucune colonne n'est profilable.

    `rows` : lignes sur lesquelles le profil est calcule (echantillon de blocs, ou premieres
    lignes quand l'echantillon est trop petit ou que SAMPLE est refuse sur une vue) ;
    `total` : nombre de lignes de l'objet, exact si tout a ete lu, sinon deduit (`total_kind`).
    """
    cols = [(c, k) for c, t in columns if (k := kind(t))]
    if not cols:
        return None
    query = {"cols": ", ".join(f'"{c}"' for c, _ in cols), "obj": f"{owner}.{name}", "n": MAX_ROWS}
    try:
        rows, sampled = client.fetch(SAMPLE.format(**query), None, MAX_ROWS, TIMEOUT)[1], True
    except oracledb.DatabaseError:  # ex. ORA-01446 : pas de SAMPLE sur cette vue
        rows, sampled = [], True
    if len(rows) < MIN_SAMPLE:
        rows, sampled = client.fetch(FIRST.format(**query), None, MAX_ROWS, TIMEOUT)[1], False
    n, capped = len(rows), len(rows) >= MAX_ROWS
    if sampled:
        total, total_kind = n * PERCENT, "minimum" if capped else "estime"
    else:
        total, total_kind = n, "minimum" if capped else "exact"
    by_column = list(zip(*rows, strict=True)) or [() for _ in cols]
    measures = {c: stats(list(v), k) for (c, k), v in zip(cols, by_column, strict=True)}
    return {"rows": n, "sampled": sampled, "total": total, "total_kind": total_kind,
            "columns": measures}  # fmt: skip


@lru_cache(maxsize=64)
def _cached(owner: str, name: str, columns: tuple, day: str) -> dict | None:
    return profile(owner, name, columns)


def profile_of_the_day(owner: str, name: str, columns: tuple) -> dict | None:
    """Comme `profile`, garde en memoire pour la journee (donnees rechargees une fois par jour)."""
    return _cached(owner, name, columns, date.today().isoformat())
