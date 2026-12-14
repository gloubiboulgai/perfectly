"""Lineage SQL Oracle, niveau table ou colonne, a partir de scripts, via sqlglot.

Les templates `#NOM#` ne sont pas du SQL : ils sont masques en `TPL#NOM#` (Oracle accepte `#`
dans un identifiant, pas en premiere position) avant le parsing, puis restitues dans les noms.
"""

import argparse
import contextlib
import sys
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import cast

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.lineage import Node, to_node
from sqlglot.lineage import lineage as _column_lineage
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope
from sqlglot.schema import MappingSchema, Schema, ensure_schema

from vivia.oracle.framework import MASKED, VIEW_VARIANTS, mask_templates, strip_noise

# Nature d'une arete colonne. `valeur` : la valeur de la cible est calculee a partir de la
# source. `filtre` : la source decide des lignes de la table cible (WHERE, GROUP BY...), la
# cible est alors `TABLE.*` ; `jointure` : de meme, lue dans un `ON` (MERGE compris). Lue dans
# une sous-requete d'une expression du SELECT, elle ne choisit que la valeur de cette colonne :
# la cible est la colonne. `table` : un `*` sur une table hors dictionnaire alimente des
# colonnes inconnues de la cible, d'ou `SOURCE.*` -> `CIBLE.*`.
VALUE, FILTER, JOIN, TABLE = "valeur", "filtre", "jointure", "table"
# Colonne ecrite sans colonne source : la source de l'arete est l'expression SQL. `constante` :
# elle ne lit aucune colonne (`SYSDATE`, `'x'`, `seq.NEXTVAL`) ; `non_resolue` : elle en lit,
# mais aucune n'a ete suivie jusqu'a une table. Hors du graphe : aucun noeud n'y mene.
CONSTANT, UNRESOLVED = "constante", "non_resolue"
_PSEUDO = {"ROWNUM", "LEVEL", "USER", "UID", "NEXTVAL", "CURRVAL"}  # pseudo-colonnes Oracle
_FILTER_CLAUSES = exp.Where | exp.Having | exp.Qualify | exp.Group

_WRITES = exp.Insert | exp.Merge | exp.Update | exp.Create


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

    return MASKED.sub(lambda m: m[1] if known(m[1]) else m[0], sql)


def default_table(
    table: str, schema: Schema, source: bool = True, db: str = "", home: str = ""
) -> tuple[tuple[str, str] | None, list[str]]:
    """(schema, nom) de la table `db.table` telle qu'Oracle la lit, et les candidats si c'est une
    supposition (vide si c'est sur). None : deja au dictionnaire, ou introuvable.

    Sans schema (ou derriere un gabarit non resolu), Oracle lit la table du schema ou s'execute
    le SQL (`home`) : c'est sur. Sinon, supposition, la zone de `home` d'abord, puis :
    1. sans schema : un `*TRG` qui la porte ;
    2. pour une source : la vue `V_<table>`, puis `V_<table>$C`, `$V`, `$CV` d'un `*INT`
       (de la zone de `db` : SDETRG.T, invisible du dictionnaire -> SDEINT.V_T). Dernier
       recours : `build.add_hidden_tables` met au dictionnaire celles qu'une vue nomme ;
    3. sans schema : tout schema qui la porte (une meme table existe souvent en SDESTG et
       DMDSTG ; sqlglot refuserait l'ambiguite)."""
    if not isinstance(schema, MappingSchema):
        return None, []
    mapping = cast("Mapping[str, Mapping[str, object]]", schema.mapping)
    name, db = table.upper(), db.upper()
    if db and name in mapping.get(db, ()):
        return None, []
    db = "" if db.startswith("TPL#") else db
    if not db and name in mapping.get(home, ()):
        return (home, name), []
    found = [] if db else [(o, name) for o in mapping if o.endswith("TRG") and name in mapping[o]]
    views = [f"V_{name}{suffix}" for suffix in ("", *VIEW_VARIANTS)] if source else []
    zone = [o for o in mapping if o.endswith("INT") and o.startswith(db[:3])]
    found += [(o, v) for v in views for o in zone if v in mapping[o]]
    found += [] if db else [(o, name) for o in mapping if name in mapping[o]]
    found = sorted(dict.fromkeys(found), key=lambda f: f[0][:3] != home[:3])  # tri stable
    return (found[0], [".".join(f) for f in found]) if found else (None, [])


def prepare(sql: str, schema: Schema) -> str:
    """SQL pret a parser : gabarits masques ou resolus, bruit retire (`strip_noise`)."""
    return resolve_known_templates(mask_templates(strip_noise(sql)), schema)


def _unmask(name: str) -> str:
    return MASKED.sub(r"#\1#", name).upper()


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
    home: str = "",
) -> list[dict]:
    """Aretes source -> cible, avec leur nature (`kind` : `valeur`, `filtre` ou `table`).

    `columns=True` donne des noeuds `TABLE.COLONNE`, plus `TABLE.*` pour toute la table : cible
    d'un filtre, ou source et cible d'un `*` sur une table hors dictionnaire. `schema` (dict
    sqlglot ou `MappingSchema` deja construit, noms masques) permet de developper les `SELECT *`
    et de nommer les colonnes d'un `INSERT` sans liste de colonnes.
    `target` : table alimentee par les `SELECT` seuls, quand c'est l'outil ETL qui les ecrit
    (lus comme `CREATE TABLE <target> AS SELECT ...`) ; sans lui, ils sont ignores. La table
    ecrite qui porte son nom, sans schema, est `target`.
    `home` : schema ou s'execute le SQL, ou Oracle cherche les tables nommees sans schema.
    Une arete dont une table a ete supposee (`default_table`) porte `suppose` : {table: candidats,
    la retenue en premier} ; celle d'une colonne rangee par sa position faute d'alias qui la
    nomme (`_by_name`), `par_position`.
    """
    edges: dict[tuple[str, str], str] = {}
    guesses: dict[str, list[str]] = {}  # table supposee -> candidats
    positional: set[str] = set()  # colonnes cibles rangees par position (`_by_name`)
    mapping = ensure_schema(schema, dialect="oracle")  # construit une seule fois
    goal = exp.to_table(prepare(target, mapping), dialect="oracle") if target else None
    for stmt in sqlglot.parse(prepare(sql, mapping), read="oracle"):
        if goal and isinstance(stmt, exp.Query):
            stmt = exp.Create(this=goal.copy(), kind="TABLE", expression=stmt)
        if not isinstance(stmt, _WRITES):
            continue
        ctes = {c.alias_or_name.upper() for c in stmt.find_all(exp.CTE)}
        written = stmt.this.find(exp.Table)
        for table in stmt.find_all(exp.Table):
            if not table.name or table.name.upper() in ctes:
                continue
            bare = not table.db or table.db.upper().startswith("TPL#")
            if goal and goal.db and table is written and bare and table.name == goal.name:
                found, candidates = (goal.db, goal.name), []
            else:
                source = table is not written
                found, candidates = default_table(table.name, mapping, source, table.db, home)
            if found:
                if not table.alias:  # `T.COL` doit encore designer la table renommee
                    table.set("alias", exp.TableAlias(this=exp.to_identifier(table.name)))
                table.set("db", exp.to_identifier(found[0]))
                table.set("this", exp.to_identifier(found[1]))
                if candidates:
                    guesses[_unmask(".".join(found))] = [_unmask(c) for c in candidates]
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
            if not c.table and MASKED.fullmatch(c.name):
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
            selected = [sel.alias_or_name.upper() for sel in query.selects]
            cols = _by_name(selected, names)
            positional |= {
                f"{out}.{_unmask(c)}" for s, c in zip(selected, cols, strict=True) if c and c != s
            }
        cols = cols or names or query.named_selects
        keys = []  # alias positionnels (doublons, expressions sans nom), sauf `*` non resolu
        for i, sel in enumerate(query.selects):
            keys.append("*" if sel.is_star else f"C{i}")
            if keys[-1] != "*":
                sel.replace(exp.alias_(sel.unalias(), keys[-1]))
        if "*" in keys and not by_name:  # un `*` non developpe couvre un nombre inconnu de
            keys = keys[: keys.index("*") + 1]  # colonnes : la suite ne se range plus
        nodes = _nodes(query, mapping, keys)
        written = {}  # expression du SELECT -> colonne cible
        for key, col, sel in zip(keys, cols, query.selects, strict=False):
            # Un `*` non developpe alimente des colonnes inconnues de la cible : lien de table.
            if key == "*":
                dst, kind = f"{out}.*", TABLE
            elif col is not None:
                dst, kind = f"{out}.{_unmask(col)}", VALUE
            else:
                continue
            written[id(sel)] = dst
            sources = list(_leaves(nodes[key], root=True)) if key in nodes else []
            for src in sources:
                edges.setdefault((src, dst), kind)
            if not sources and kind == VALUE:
                text, kind = _unsourced(sel.unalias())
                edges.setdefault((text, dst), kind)
        found, missed = _filter_sources(query, mapping, written)
        for src, dst, kind in found:
            if src.rsplit(".", 1)[0] != out:  # MERGE ON / UPDATE WHERE sur la cible elle-meme
                edges.setdefault((src, dst or f"{out}.*"), kind)
        for text in missed:  # signale, comme une valeur non suivie, jamais perdu en silence
            edges.setdefault((text, f"{out}.*"), UNRESOLVED)
    result = []
    for (s, t), k in edges.items():
        tables = (s, t) if not columns else (s.rsplit(".", 1)[0], t.rsplit(".", 1)[0])
        edge: dict = {"source": s, "target": t, "kind": k}
        if found := {x: guesses[x] for x in tables if x in guesses}:
            edge["suppose"] = found
        if columns and t in positional:
            edge["par_position"] = True
        result.append(edge)
    return result


def _unsourced(expr: exp.Expr) -> tuple[str, str]:
    """(texte, nature) de l'expression qui ecrit une colonne sans source : `constante`, sauf si
    elle lit une colonne (`non_resolue`)."""
    text = " ".join(MASKED.sub(r"#\1#", expr.sql(dialect="oracle")).split())[:80]
    read = any(c.name.upper() not in _PSEUDO for c in expr.find_all(exp.Column))
    return text, UNRESOLVED if read else CONSTANT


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


def _filter_sources(
    query: exp.Query, schema: Schema, written: dict[int, str]
) -> tuple[set[tuple[str, str, str]], set[str]]:
    """Colonnes lues pour choisir les lignes (WHERE, ON, GROUP BY, HAVING, QUALIFY, sous-requete
    d'un EXISTS ou d'un IN), suivies jusqu'aux tables : (source, cible, nature `filtre` ou
    `jointure`) ; a part, le texte de celles qu'on ne sait pas suivre. La cible est la colonne
    de `written` ({id d'une expression du SELECT: colonne}) dont une sous-requete lit la source,
    sinon "" (toute la table). Un echec ne coute que les filtres, et il est signale."""
    found: set[tuple[str, str, str]] = set()
    missed: set[str] = set()
    try:
        for scope in traverse_scope(query):
            for col in scope.columns:
                kind = _filter_kind(col)
                if not kind or (not col.table and col.name.upper() in _PSEUDO):
                    continue
                # Sans prefixe ni dictionnaire, une colonne d'une requete sur une seule table
                # est a elle, comme pour les valeurs.
                table = col.table or (next(iter(scope.sources)) if len(scope.sources) == 1 else "")
                named = exp.column(col.name, table=table)
                sources = list(_column_sources(named, scope, schema)) if table else []
                dst = next((written[id(a)] for a in _ancestors(col) if id(a) in written), "")
                found.update((src, dst, kind) for src in sources)
                if not sources:
                    missed.add(" ".join(MASKED.sub(r"#\1#", col.sql(dialect="oracle")).split()))
    except (SqlglotError, ValueError, KeyError) as err:
        missed.add(f"filtres non suivis ({type(err).__name__})")
    return found, missed


def _filter_kind(node: exp.Expr) -> str | None:
    """`jointure` (ON, USING, ou egalite entre deux tables dans un WHERE : `FROM A, B WHERE
    a.K = b.K(+)`), `filtre` (WHERE, GROUP BY...) ou None : la clause la plus proche."""
    child, eq = node, None
    for parent in _ancestors(node):
        if isinstance(parent, exp.Join) and child.arg_key in ("on", "using"):
            return JOIN
        if isinstance(parent, exp.Where) and eq and _joins(eq):
            return JOIN
        if isinstance(parent, _FILTER_CLAUSES):
            return FILTER
        eq = eq or (parent if isinstance(parent, exp.EQ) else None)
        child = parent
    return None


def _joins(eq: exp.EQ) -> bool:
    """Chaque cote lit des colonnes, et pas des memes tables : `a.K = b.K`, pas `a.X = 1`."""
    left, right = ({c.table for c in side.find_all(exp.Column)} for side in (eq.left, eq.right))
    return bool(left and right) and not left & right


def _ancestors(node: exp.Expr) -> Iterator[exp.Expr]:
    while node.parent:
        node = node.parent
        yield node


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
    arrow = {FILTER: "-. filtre .->", JOIN: "-. jointure .->", TABLE: "-. table .->"}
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
    sql = args.script.read_text(encoding="utf-8") if args.script else sys.stdin.read()
    target = args.target or (args.script.stem if args.script else None)
    edges = lineage(sql, columns=args.columns, target=target)
    if args.md:
        args.md.write_text(to_mermaid(edges, args.columns), encoding="utf-8")
    for e in edges:
        print(f"{e['source']} -> {e['target']}")
