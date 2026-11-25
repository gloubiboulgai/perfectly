"""Lineage SQL Oracle, niveau table ou colonne, a partir de scripts, via sqlglot.

Les templates `#NOM#` ne sont pas du SQL : ils sont masques en `TPL#NOM#` (Oracle accepte `#`
dans un identifiant, pas en premiere position) avant le parsing, puis restitues dans les noms.
"""

import argparse
import contextlib
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import cast

import sqlglot
from sqlglot import exp
from sqlglot.dialects.oracle import Oracle
from sqlglot.errors import SqlglotError
from sqlglot.lineage import Node, to_node
from sqlglot.lineage import lineage as _column_lineage
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope
from sqlglot.schema import MappingSchema, Schema, ensure_schema

# Nature d'une arete colonne. `valeur` : la valeur de la cible est calculee a partir de la
# source. `filtre` : la source decide des lignes de la table cible (WHERE, ON, GROUP BY...),
# la cible est alors `TABLE.*`. `table` : un `*` sur une table hors dictionnaire alimente des
# colonnes inconnues de la cible, d'ou `SOURCE.*` -> `CIBLE.*`.
VALUE, FILTER, TABLE = "valeur", "filtre", "table"
_FILTER_CLAUSES = exp.Where | exp.Having | exp.Qualify | exp.Group

# `$` est un caractere d'identifiant Oracle valide : il apparait dans des noms reels (T$, P_X$1).
_TPL = re.compile(r"#([\w$]+)#")
_TPL_TABLE = re.compile(r"#([\w$]+(?:\.[\w$]+)+)#")  # #SCHEMA.TABLE# : une table templatifiee
_MASK = re.compile(r"TPL#([\w$]+)#")
_WRITES = exp.Insert | exp.Merge | exp.Update | exp.Create
# Chaines et commentaires (laisses tels quels), marqueur de jointure externe `(+)`, precision
# d'un type intervalle (`INTERVAL DAY(9) TO SECOND(9)`, que sqlglot refuse), prefixe `C0$`/`CX$`
# d'une table de travail du framework (`C0$F_T` est la table `F_T` du dictionnaire).
_NOISE = re.compile(
    r"'(?:[^']|'')*'|--[^\n]*|/\*.*?\*/|\(\s*\+\s*\)|\b(YEAR|DAY|SECOND)\s*\(\s*\d+\s*\)"
    r"|(?<![\w$])C[0X]\$(?=\w)",
    re.S | re.I,
)
# `GLOB` est un operateur SQLite pour sqlglot ; en Oracle c'est un nom comme un autre (alias).
Oracle.Tokenizer.KEYWORDS.pop("GLOB", None)


def mask_templates(sql: str) -> str:
    """Remplace `#NOM#` par `TPL#NOM#`, un identifiant Oracle valide, pour que sqlglot le
    traite comme un nom plutot que de bloquer sur `#` en premiere position. Un nom de table
    templatifie `#SCHEMA.TABLE#` devient simplement `SCHEMA.TABLE`."""
    return _TPL.sub(r"TPL#\1#", _TPL_TABLE.sub(r"\1", sql))


def resolve_known_templates(sql: str, schema: Schema) -> str:
    """`TPL#NOM#` -> `NOM` quand NOM est un schema ou une table du dictionnaire : `#DMDTRG#.#T#`
    se lit `DMDTRG.T` et retrouve ses colonnes. Sans cela, qualify ne connait pas la table et
    ne sait pas rattacher une colonne non prefixee (`cd_calendrier`) a sa source. Un gabarit
    inconnu (`#PNDATE#`, `#SCH#_STG`) reste masque."""
    if "TPL#" not in sql or not isinstance(schema, MappingSchema) or schema.empty:
        return sql
    mapping = cast("Mapping[str, Mapping[str, object]]", schema.mapping)

    def known(name: str) -> bool:
        key = name.upper()
        return key in mapping or any(key in tables for tables in mapping.values())

    return _MASK.sub(lambda m: m[1] if known(m[1]) else m[0], sql)


def default_table(
    table: str, schema: Schema, source: bool = True, db: str = ""
) -> tuple[str, str] | None:
    """(schema, nom) de la table `db.table` absente du dictionnaire, ou nommee sans schema
    (`db` vide ou gabarit non resolu), dans cet ordre :
    1. sans schema : un `*TRG` qui la porte ;
    2. pour une source : la vue `V_<table>`, puis `V_<table>$C`, `$V`, `$CV` d'un `*INT`
       (de la zone de `db` : SDETRG.T -> SDEINT.V_T) ;
    3. sans schema : le premier schema qui la porte (une meme table existe souvent en SDESTG et
       DMDSTG ; sqlglot refuserait l'ambiguite).
    None si la table est deja au dictionnaire, ou introuvable."""
    if not isinstance(schema, MappingSchema):
        return None
    mapping = cast("Mapping[str, Mapping[str, object]]", schema.mapping)
    name, db = table.upper(), "" if db.upper().startswith("TPL#") else db.upper()
    if db and name in mapping.get(db, ()):
        return None
    found = [] if db else [(o, name) for o in mapping if o.endswith("TRG") and name in mapping[o]]
    views = [f"V_{name}{suffix}" for suffix in ("", "$C", "$V", "$CV")] if source else []
    zone = [o for o in mapping if o.endswith("INT") and o.startswith(db[:3])]
    found += [(o, v) for v in views for o in zone if v in mapping[o]]
    found += [] if db else [(o, name) for o in mapping if name in mapping[o]]
    return found[0] if found else None


def prepare(sql: str, schema: Schema) -> str:
    """SQL pret a parser : gabarits masques ou resolus, bruit retire (`strip_noise`)."""
    return resolve_known_templates(mask_templates(strip_noise(sql)), schema)


def strip_noise(sql: str) -> str:
    """Retire les `(+)` de jointure externe, la precision des types intervalle et les prefixes
    `C0$`/`CX$` : ils ne changent pas quelle colonne alimente laquelle, et genent sqlglot."""
    return _NOISE.sub(lambda m: m[0] if m[0][0] in "'-/" else m[1] or "", sql)


def _unmask(name: str) -> str:
    return _MASK.sub(r"#\1#", name).upper()


def _name(table: exp.Table) -> str:
    return _unmask(".".join(p.name for p in table.parts))


def _query(stmt: exp.Expr) -> tuple[exp.Query | None, list[str] | None]:
    """Requete dont la i-eme sortie alimente la i-eme colonne cible, et ces colonnes (None :
    celles de la requete, une fois les `*` developpes)."""
    if isinstance(stmt, exp.Update):
        sets = stmt.expressions
        query = exp.select(*(e.expression for e in sets)).from_(stmt.this)
        if where := stmt.args.get("where"):  # les lignes mises a jour : des filtres
            query = query.where(where.this)
        return query, [e.this.name for e in sets]
    if isinstance(stmt, exp.Merge):
        pairs = []
        for then in (w.args["then"] for w in stmt.args["whens"].expressions):
            if isinstance(then, exp.Update):
                pairs += [(e.this, e.expression) for e in then.expressions]
            elif isinstance(then, exp.Insert) and then.this:
                pairs += zip(then.this.expressions, then.expression.expressions, strict=False)
        query = exp.select(*(v for _, v in pairs)).from_(stmt.args["using"])
        return query.join(stmt.this, on=stmt.args["on"]), [c.name for c, _ in pairs]
    query = stmt.expression
    if not isinstance(query, exp.Query):
        return None, None
    schema = stmt.this if isinstance(stmt.this, exp.Schema) else None
    return query, [c.name for c in schema.expressions] if schema else None


def lineage(
    sql: str,
    columns: bool = False,
    schema: dict | Schema | None = None,
    target: str | None = None,
) -> list[dict[str, str]]:
    """Aretes source -> cible, avec leur nature (`kind` : `valeur`, `filtre` ou `table`).

    `columns=True` donne des noeuds `TABLE.COLONNE`, plus `TABLE.*` pour toute la table : cible
    d'un filtre, ou source et cible d'un `*` sur une table hors dictionnaire. `schema` (dict
    sqlglot ou `MappingSchema` deja construit, noms masques) permet de developper les `SELECT *`
    et de nommer les colonnes d'un `INSERT` sans liste de colonnes.
    `target` : table alimentee par les `SELECT` seuls, quand c'est l'outil ETL qui les ecrit
    (lus comme `CREATE TABLE <target> AS SELECT ...`) ; sans lui, ils sont ignores.
    """
    edges: dict[tuple[str, str], str] = {}
    mapping = ensure_schema(schema, dialect="oracle")  # construit une seule fois
    for stmt in sqlglot.parse(prepare(sql, mapping), read="oracle"):
        if target and isinstance(stmt, exp.Query):
            table = exp.to_table(prepare(target, mapping), dialect="oracle")
            stmt = exp.Create(this=table, kind="TABLE", expression=stmt)
        if not isinstance(stmt, _WRITES):
            continue
        ctes = {c.alias_or_name.upper() for c in stmt.find_all(exp.CTE)}
        written = stmt.this.find(exp.Table)
        for table in stmt.find_all(exp.Table):
            named = table.name and table.name.upper() not in ctes
            source = table is not written
            if named and (found := default_table(table.name, mapping, source, table.db)):
                if not table.alias:  # `T.COL` doit encore designer la table renommee
                    table.set("alias", exp.TableAlias(this=exp.to_identifier(table.name)))
                table.set("db", exp.to_identifier(found[0]))
                table.set("this", exp.to_identifier(found[1]))
        out = _name(stmt.this.find(exp.Table))
        if not columns:
            skip = {out} | {c.alias_or_name.upper() for c in stmt.find_all(exp.CTE)}
            edges |= {
                (s, out): VALUE for s in map(_name, stmt.find_all(exp.Table)) if s not in skip
            }
            continue
        query, cols = _query(stmt.copy())
        if query is None:
            continue
        for c in list(query.find_all(exp.Column)):  # `SELECT #pndate#` : une valeur
            if not c.table and _MASK.fullmatch(c.name):
                c.replace(exp.Literal.string(_unmask(c.name)))
        query = qualify(
            query,
            schema=mapping,
            dialect="oracle",
            validate_qualify_columns=False,
            identify=False,
        )
        # INSERT : Oracle range le i-eme SELECT dans la i-eme colonne (de la liste, sinon de la
        # table), quels que soient les alias. SELECT seul ecrit par l'outil ETL, ou vue
        # (`Create`) : `_by_name`.
        into = stmt.this.find(exp.Table)
        names = mapping.column_names(into) if into else []
        by_name = isinstance(stmt, exp.Create) and not cols and bool(names)
        if by_name:
            cols = _by_name([sel.alias_or_name.upper() for sel in query.selects], names)
        cols = cols or names or query.named_selects
        keys = []  # alias positionnels (doublons, expressions sans nom), sauf `*` non resolu
        for i, sel in enumerate(query.selects):
            keys.append("*" if sel.is_star else f"C{i}")
            if keys[-1] != "*":
                sel.replace(exp.alias_(sel.unalias(), keys[-1]))
        if "*" in keys and not by_name:  # un `*` non developpe couvre un nombre inconnu de
            keys = keys[: keys.index("*") + 1]  # colonnes : la suite ne se range plus
        nodes = _nodes(query, mapping, keys)
        for key, col in zip(keys, cols, strict=False):
            if key not in nodes:
                continue
            # Un `*` non developpe alimente des colonnes inconnues de la cible : lien de table.
            if key == "*":
                dst, kind = f"{out}.*", TABLE
            elif col is not None:
                dst, kind = f"{out}.{_unmask(col)}", VALUE
            else:
                continue
            for src in _leaves(nodes[key], root=True):
                edges.setdefault((src, dst), kind)
        for src in _filter_sources(query, mapping):
            if src.rsplit(".", 1)[0] != out:  # MERGE ON / UPDATE WHERE sur la cible elle-meme
                edges.setdefault((src, f"{out}.*"), FILTER)
    return [{"source": s, "target": t, "kind": k} for (s, t), k in edges.items()]


def _leaves(node: Node, column: str = "", root: bool = False) -> Iterator[str]:
    """`TABLE.COLONNE` des feuilles de `node`. Une feuille `*` (table hors dictionnaire) prend le
    nom de la colonne qui la lit quand il est connu (`c.K` sur `SELECT * FROM T` -> `T.K`) ;
    `root` : le nom du noeud de depart est un alias de sortie (`C0`), pas une colonne lue."""
    name = node.name.rsplit(".", 1)[-1].strip('"')
    column = column if root or name == "*" else name
    if not node.downstream:
        if isinstance(node.expression, exp.Table):
            yield f"{_name(node.expression)}.{_unmask(column or '*')}"
        return
    for child in node.downstream:
        yield from _leaves(child, column)


def _filter_sources(query: exp.Query, schema: Schema) -> set[str]:
    """Colonnes lues pour choisir les lignes (WHERE, ON, GROUP BY, HAVING, QUALIFY, sous-requete
    d'un EXISTS ou d'un IN), suivies jusqu'aux tables. Un echec ne coute que les filtres."""
    found: set[str] = set()
    with contextlib.suppress(SqlglotError, ValueError, KeyError):
        for scope in traverse_scope(query):
            for col in scope.columns:
                if col.table and _in_filter(col):
                    found.update(_column_sources(col, scope, schema))
    return found


def _in_filter(node: exp.Expr) -> bool:
    child, parent = node, node.parent
    while parent:
        on = isinstance(parent, exp.Join) and child.arg_key in ("on", "using")
        if on or isinstance(parent, _FILTER_CLAUSES):
            return True
        child, parent = parent, parent.parent
    return False


def _column_sources(col: exp.Column, scope: Scope, schema: Schema) -> Iterator[str]:
    """Colonnes physiques derriere `col`, a travers CTE et sous-requetes ; une colonne correlee
    est cherchee dans les portees englobantes."""
    owner: Scope | None = scope
    while owner and col.table not in owner.sources:
        owner = owner.parent
    source = owner.sources[col.table] if owner else None
    if isinstance(source, exp.Table):
        yield f"{_name(source)}.{_unmask(col.name)}"
    elif isinstance(source, Scope):
        yield from _leaves(to_node(col.name, source, "oracle", schema), col.name)


def _by_name(selected: list[str], names: Sequence[str]) -> list[str | None]:
    """Colonne cible de chaque expression d'un SELECT seul : celle de son alias si la cible la
    porte, sinon celle de sa position si aucun alias ne l'a prise ; apres un `*` non developpe,
    la position ne dit plus rien. None : rattachee a rien."""
    claimed, cols, star = set(selected) & set(names), [], False
    for i, name in enumerate(selected):
        free = not star and i < len(names) and names[i] not in claimed
        cols.append(name if name in names else names[i] if free else None)
        star |= name == "*"
    return cols


def _nodes(query: exp.Query, schema: Schema, keys: list[str]) -> dict[str, Node]:
    """Lineage de chaque colonne de sortie. Si sqlglot echoue sur une colonne (`Could not find X`
    dans un UNION dont les branches ne la nomment pas pareil), les autres sont gardees."""
    try:
        return _column_lineage(None, query, schema, dialect="oracle")
    except ValueError:
        nodes = {}
        for key in (k for k in keys if k != "*"):
            with contextlib.suppress(ValueError):
                nodes[key] = _column_lineage(key, query, schema, dialect="oracle")
        return nodes


def to_mermaid(edges: list[dict[str, str]], columns: bool = False) -> str:
    """Bloc Markdown ```mermaid (rendu tel quel par Open WebUI, GitHub, VS Code...) ;
    en mode colonne, une boite par table."""
    ids: dict[str, str] = {}
    tables: dict[str, list[str]] = {}
    for node in (n for e in edges for n in (e["source"], e["target"])):
        if node not in ids:
            ids[node] = f"n{len(ids)}"
            tables.setdefault(node.rsplit(".", 1)[0] if columns else node, []).append(node)

    def label(text: str) -> str:
        return '"' + text.replace("#", "#35;").replace('"', "#quot;") + '"'

    lines = ["```mermaid", "flowchart LR"]
    for i, (table, nodes) in enumerate(tables.items()):
        if columns:
            lines.append(f"  subgraph t{i}[{label(table)}]")
            lines += [f"    {ids[n]}[{label(n.rsplit('.', 1)[-1])}]" for n in nodes]
            lines.append("  end")
        else:
            lines.append(f"  {ids[table]}[{label(table)}]")
    arrow = {FILTER: "-. filtre .->", TABLE: "-. table .->"}
    lines += [
        f"  {ids[e['source']]} {arrow.get(e.get('kind', VALUE), '-->')} {ids[e['target']]}"
        for e in edges
    ]
    return "\n".join([*lines, "```", ""])


def main() -> None:
    parser = argparse.ArgumentParser(description="Lineage d'un script SQL Oracle.")
    parser.add_argument("script", nargs="?", type=Path, help="fichier SQL (stdin par defaut)")
    parser.add_argument("-c", "--columns", action="store_true", help="lineage par colonne")
    parser.add_argument("--md", type=Path, help="ecrit le graphe (Mermaid) dans ce fichier .md")
    parser.add_argument(
        "-t", "--target", help="cible des SELECT seuls (defaut : nom du fichier sans extension)"
    )
    args = parser.parse_args()
    sql = args.script.read_text() if args.script else sys.stdin.read()
    target = args.target or (args.script.stem if args.script else None)
    edges = lineage(sql, columns=args.columns, target=target)
    if args.md:
        args.md.write_text(to_mermaid(edges, args.columns))
    for e in edges:
        print(f"{e['source']} -> {e['target']}")
