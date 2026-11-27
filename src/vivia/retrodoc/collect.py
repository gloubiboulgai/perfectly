"""Faits deterministes : tout ce que le code sait d'une table sans LLM."""

import re
from collections import Counter

from vivia.oracle.client import fetch
from vivia.oracle.framework import base_name, select
from vivia.oracle.profile import profile_of_the_day
from vivia.retrodoc import sql

ALL = 10_000_000  # pas de plafond de lignes pour ces requetes
DOC_ZONES = ("SDA", "SDE")


def framework() -> dict:
    """TRAC_DATA (noms du framework, sans schema), tables connues et frequence par flux,
    charges une fois."""
    _, tables = fetch(sql.TABLES, max_rows=ALL)
    _, trac = fetch(sql.TRAC_CURRENT.format(source=select(*sql.TRAC)), max_rows=ALL)
    _, flows = fetch(select(*sql.FLOWS), max_rows=ALL)
    return {
        "tables": dict(reversed(tables)),  # en cas de doublon, le premier schema (tri par owner)
        "trac": [(ch, base_name(cible), base_name(src)) for ch, cible, src in trac],
        "frequence": {(ch, fl): freq for ch, fl, freq in flows},
    }


def strategic(fw: dict, n: int) -> dict[str, int]:
    """Les `n` tables SDA/SDE lues par le plus de cibles : {SCHEMA.TABLE: nb de cibles}."""
    reads = {(fw["tables"].get(src, ""), ch, cible) for ch, cible, src in fw["trac"]}
    counts = Counter(table for table, _, _ in reads if table[:3] in DOC_ZONES)
    return dict(counts.most_common(n))


def facts(table: str, fw: dict, glossary: dict[str, str]) -> dict:
    """Dictionnaire, profil, exemples, flux, SQL producteur et glossaire utile d'une table."""
    owner, name = table.split(".")
    cols = columns(table)
    _, pk = fetch(sql.PK, {"owner": owner, "name": name})
    _, comment = fetch(sql.TABLE_COMMENT, {"owner": owner, "name": name})
    _, ops = fetch(sql.OPERATIONS.format(source=select(*sql.OPS)), {"t": name}, max_rows=ALL)
    sample, profiled = profile(table, cols)
    producers = sorted({(ch, fl) for ch, fl, _, cible, _ in ops if base_name(cible) == name})
    read = {src for _, cible, src in fw["trac"] if cible == name}
    sources = sorted(fw["tables"][src] for src in read if src in fw["tables"])
    words = set(re.findall(r"[A-Z0-9]+", " ".join([table, *cols, *(op[4] or "" for op in ops)])))
    return {
        "table": table,
        "commentaire": comment[0][0] if comment else None,
        "pk": [r[0] for r in pk],
        "echantillon": sample,
        "colonnes": profiled,
        "exemples": examples(table),
        "producteurs": [
            {"flux": f"{ch}.{fl}", "frequence": fw["frequence"].get((ch, fl))}
            for ch, fl in producers
        ],
        "consommateurs": sorted({f"{ch}.{cible}" for ch, cible, src in fw["trac"] if src == name}),
        "sources": {s: [describe(c, t, m) for c, (t, m) in columns(s).items()] for s in sources},
        "operations": [
            {"flux": f"{ch}.{fl}", "ordre": ordre, "table_cible": cible, "sql": text}
            for ch, fl, ordre, cible, text in ops
        ],
        "glossaire": {k: v for k, v in glossary.items() if k.upper() in words},
    }


def columns(table: str) -> dict[str, tuple[str, str | None]]:
    """{colonne: (type, commentaire)} dans l'ordre de la table."""
    owner, name = table.split(".")
    _, rows = fetch(sql.COLUMNS, {"owner": owner, "name": name}, max_rows=ALL)
    return {c: (t, m) for c, t, m in rows}


def describe(col: str, typ: str, comment: str | None) -> str:
    return f"{col} {typ}" + (f" -- {comment}" if comment else "")


def profile(table: str, cols: dict) -> tuple[int, list[dict]]:
    """Taux de nulls et cardinalite : le profil commun a describe_table, au format de la doc."""
    owner, name = table.split(".")
    result = profile_of_the_day(owner, name, tuple((c, t) for c, (t, _) in cols.items()))
    n, stats = (result["rows"], result["columns"]) if result else (0, {})
    return n, [
        {
            "nom": c,
            "type": t,
            "commentaire": m,
            "taux_null": round(1 - stats[c]["non_null"] / n, 3) if c in stats and n else None,
            "cardinalite": stats[c]["distinct"] if c in stats else None,
        }
        for c, (t, m) in cols.items()
    ]


def examples(table: str) -> list[dict]:
    """5 lignes, valeurs tronquees : montre au LLM a quoi ressemblent les donnees."""
    names, rows = fetch(sql.EXAMPLES.format(table=table))
    return [
        {c: None if v is None else str(v)[:40] for c, v in zip(names, r, strict=True)} for r in rows
    ]
