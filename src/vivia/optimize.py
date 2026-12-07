"""Optimiser un flux : un agent reecrit ses operations, la reecriture s'execute dans le bac a
sable a cote de la version actuelle, puis les deux sont comparees (resultat, duree, taille).

Le bac a sable est le schema du compte `SANDBOX_USER` (le compte personnel, en acceptation) :
la seule connexion de vivia qui ecrit, hors de `vivia/tools/`, et toute instruction y passe par
`ensure_sandbox`. Une execution (REF et REF2 : la version actuelle, deux fois ; NEW : la
reecriture) redirige chaque table ecrite par le flux vers `<SANDBOX>.<RUN>$<SCHEMA>$<TABLE>`,
avec les vues d'interface citees au-dessus d'elle (un niveau : une vue sur une telle vue n'est
pas suivie). Les tables seulement lues restent a leur place.

Le moteur PL/SQL du framework n'est pas appele, il est imite : une cible qui existe est copiee
vide si sa premiere operation est un SELECT (rechargement), avec ses lignes sinon (MERGE,
UPDATE : incremental) ; un SELECT/WITH s'insere dans sa cible (`CREATE TABLE ... AS` si elle
n'existe pas encore), toute autre instruction s'execute telle quelle.
"""

import argparse
import json
import re
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from itertools import chain
from pathlib import Path

import oracledb
import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from vivia.bench import harness
from vivia.oracle import client, framework
from vivia.oracle.sql_guard import RejectedSQL
from vivia.settings import settings

PROMPT = Path("src/vivia/optimize.md")
RUNS = Path("artifacts/optimize")
MAX_TRIES = 5  # essais de `try_flow` par campagne ; les suivants se font a la main (--try)
OP_KEYS = ("target_schema", "target_table", "operation")
FREQUENCY = "LOAD_FREQUENCY"  # colonne de V_M_FLOW_DATA_ALL : nom a confirmer sur la base reelle
LOBS = ("CLOB", "NCLOB", "BLOB", "BFILE", "LONG", "LONG RAW")  # ni GROUP BY, ni MINUS
WRITES = (exp.Create, exp.Drop, exp.Insert, exp.Merge, exp.Update, exp.Delete, exp.TruncateTable)


def _tenth(today: date) -> date:
    """Le dernier 10 du mois passe, hier compris."""
    day = today - timedelta(days=1)
    month = day if day.day >= 10 else day.replace(day=1) - timedelta(days=1)
    return month.replace(day=10)


# `#PNDATE#` teste selon la frequence du flux : sa derniere date de traitement passee. Les
# libelles sont ceux de la base de test, a aligner sur ceux de la base reelle.
PNDATES: dict[str, Callable[[date], date]] = {
    "DAILY": lambda today: today - timedelta(days=1),
    "MONTHLY": lambda today: today.replace(day=1) - timedelta(days=1),
    "MONTHLY+10": _tenth,
}

TRY_FLOW = harness.spec(
    "try_flow",
    "Run the rewritten flow in the sandbox next to the current one, and compare them: result, "
    "duration and size. You get the Oracle error (operation, line) or the differing tables.",
    {
        "type": "object",
        "properties": {
            "operations": {
                "type": "array",
                "description": "The rewritten operations, in execution order.",
                "items": {
                    "type": "object",
                    "properties": {
                        "target_schema": {"type": "string", "description": "e.g. 'DMDTRG'"},
                        "target_table": {"type": "string", "description": "e.g. 'F_OPERATION'"},
                        "operation": {
                            "type": "string",
                            "description": "A SELECT/WITH loading the target, or a MERGE, "
                            "INSERT, UPDATE or DELETE on it; templates like #PNDATE# kept.",
                        },
                    },
                    "required": list(OP_KEYS),
                },
            }
        },
        "required": ["operations"],
    },
)

# --- queries ---

FLOW = (
    " WHERE flow_name = :flow AND (:chain IS NULL OR chain_name = :chain)"
    " AND validity_end_date > SYSDATE"
)
EXISTS = "SELECT COUNT(*) FROM all_tables WHERE owner = :owner AND table_name = :name"
VIEW_TEXT = "SELECT text FROM all_views WHERE owner = :owner AND view_name = :name"
COLUMNS = (
    "SELECT column_name, data_type FROM all_tab_columns"
    " WHERE owner = :owner AND table_name = :name ORDER BY column_id"
)
GROUPED = "SELECT {cols}, COUNT(*) VIVIA$N FROM {table} GROUP BY {cols}"
DIFF = (
    "SELECT (SELECT COUNT(*) FROM {left}), (SELECT COUNT(*) FROM {right}),"
    " (SELECT COUNT(*) FROM ({a} MINUS {b})), (SELECT COUNT(*) FROM ({b} MINUS {a})) FROM dual"
)

# --- sandbox ---


def sandbox_schema() -> str:
    """Le schema du bac a sable. Vide, toute cible non qualifiee passerait le garde-fou."""
    if not settings.SANDBOX_USER:
        raise SystemExit("SANDBOX_USER absent : le compte Oracle du bac a sable, dans .env")
    return settings.SANDBOX_USER.upper()


def sandbox() -> oracledb.Connection:
    """La connexion du bac a sable : le compte `SANDBOX_USER`, sur la base de `ORACLE_DSN`."""
    return oracledb.connect(
        dsn=settings.ORACLE_DSN, user=sandbox_schema(), password=settings.SANDBOX_PASSWORD
    )


def sandbox_name(run: str, name: str) -> str:
    """`SCHEMA.OBJET` dans le bac a sable, pour l'execution `run`."""
    return f"{sandbox_schema()}.{run}${name.replace('.', '$')}"


def parse(sql: str) -> exp.Expr:
    """L'unique instruction de `sql`, gabarits masques et bruit retire ; sinon `RejectedSQL`."""
    try:
        prepared = framework.mask_templates(framework.strip_noise(sql))
        statements = [s for s in sqlglot.parse(prepared, read="oracle") if s]
    except ParseError as err:
        raise RejectedSQL(f"SQL illisible par sqlglot ({str(err).splitlines()[0]})") from err
    if len(statements) != 1:
        raise RejectedSQL(f"une seule instruction attendue, {len(statements)} trouvee(s)")
    return statements[0]


def ensure_sandbox(sql: str) -> None:
    """Leve `RejectedSQL` si `sql` peut ecrire hors du bac a sable : passent une lecture, et une
    ecriture dont chaque cible est qualifiee par son schema. En plus des droits Oracle."""
    stmt = parse(sql)
    if isinstance(stmt, exp.Query):
        return
    kind = stmt.args.get("kind") if isinstance(stmt, exp.Create | exp.Drop) else "TABLE"
    if not isinstance(stmt, WRITES) or kind not in ("TABLE", "VIEW"):
        raise RejectedSQL(
            "seuls SELECT, CREATE ou DROP de TABLE ou VIEW, INSERT, MERGE, UPDATE, DELETE et "
            "TRUNCATE s'executent dans le bac a sable : ni PL/SQL, ni autre DDL"
        )
    target = stmt if isinstance(stmt, exp.Drop | exp.TruncateTable) else stmt.this
    tables = list(target.find_all(exp.Table)) if isinstance(target, exp.Expr) else []
    outside = [t.sql("oracle") for t in tables if owner(t) != sandbox_schema()]
    if outside or not tables:
        raise RejectedSQL(
            f"ecriture hors du bac a sable {sandbox_schema()} : "
            f"{', '.join(outside) or 'cible introuvable'}. N'ecrire que dans une cible declaree "
            "(target_schema, target_table)"
        )


def owner(table: exp.Table) -> str:
    """Le schema tel qu'Oracle le lit : majuscules, sauf entre guillemets."""
    db = table.args.get("db")
    return "" if db is None else db.this if db.quoted else db.this.upper()


def run_sql(conn: oracledb.Connection, sql: str, params: dict | None = None) -> list[tuple]:
    """Toute instruction du bac a sable passe ici : `ensure_sandbox`, execution, commit."""
    ensure_sandbox(sql)
    with conn.cursor() as cursor:
        cursor.execute(sql, params or {})
        rows = cursor.fetchall() if cursor.description else []
    conn.commit()
    return rows


# --- flow ---


def where(name: str) -> dict[str, str]:
    """Les binds `owner` et `name` de `SCHEMA.OBJET`."""
    owner, _, bare = name.partition(".")
    return {"owner": owner, "name": bare}


def key(op: dict) -> str:
    """La cible d'une operation, `SCHEMA.TABLE`."""
    return f"{op['target_schema']}.{op['target_table']}".strip().upper()


def flow(name: str, chain_name: str | None) -> tuple[str, list[dict]]:
    """La chaine du flux et ses operations valides, dans l'ordre."""
    columns = "chain_name, " + ", ".join(OP_KEYS)
    sql = framework.select(framework.OPERATIONS, columns) + FLOW + " ORDER BY operation_nr"
    rows = client.fetch(sql, {"flow": name, "chain": chain_name})[1]
    chains = sorted({row[0] for row in rows})
    if not rows:
        raise SystemExit(f"flux {name} sans operation valide dans {framework.OPERATIONS}")
    if len(chains) > 1:
        raise SystemExit(f"flux {name} dans {', '.join(chains)} : preciser CHAINE.{name}")
    return chains[0], [dict(zip(OP_KEYS, row[1:], strict=True)) for row in rows]


def frequency(chain_name: str, name: str) -> str:
    """La frequence du flux, lue dans `FLOW_DATA.FREQUENCY`."""
    sql = framework.select(framework.FLOW_DATA, FREQUENCY) + FLOW
    rows = client.fetch(sql, {"flow": name, "chain": chain_name})[1]
    return str(rows[0][0] or "").strip().upper() if rows else ""


def pndate(freq: str, today: date) -> str:
    """`#PNDATE#` (AAAAMMJJ) pour la frequence `freq`."""
    if freq not in PNDATES:
        raise SystemExit(
            f"frequence {freq or 'absente'} ({framework.FLOW_DATA}.{FREQUENCY}) : connues "
            f"{', '.join(PNDATES)} ; ajouter sa date dans optimize.PNDATES"
        )
    return f"{PNDATES[freq](today):%Y%m%d}"


def render(sql: str, date_: str) -> str:
    """`#PNDATE#` remplace ; un autre gabarit leve `ValueError`, qui les nomme."""
    sql = re.sub(r"#\s*PNDATE\s*#", date_, sql, flags=re.I)
    if left := sorted(set(framework.MASKED.findall(framework.mask_templates(sql)))):
        names = ", ".join(f"#{t}#" for t in left)
        raise ValueError(f"gabarit(s) sans valeur : {names} ; seul #PNDATE# est connu")
    return sql


def qualified(names: list[str]) -> re.Pattern:
    """Les noms `SCHEMA.OBJET`, casse et blancs autour du point libres, entiers (`$` compris)."""
    parts = [r"\s*\.\s*".join(map(re.escape, n.split("."))) for n in sorted(names, key=len)[::-1]]
    return re.compile(rf"(?<![\w$#])(?:{'|'.join(parts)})(?![\w$#])", re.I)


def redirect(sql: str, names: dict[str, str]) -> str:
    """Chaque nom qualifie de `names` remplace par son nom dans le bac a sable. Texte, pas
    sqlglot : le SQL reste fidele (hints, syntaxe Oracle) et ses lignes a leur place."""
    if not names:
        return sql
    return qualified(list(names)).sub(lambda m: names[re.sub(r"\s", "", m[0]).upper()], sql)


def interface_views(table: str) -> list[str]:
    """Les vues d'interface possibles de `table` : `<ZONE>INT.V_<TABLE>` et ses variantes."""
    schema, _, name = table.partition(".")
    return [f"{schema[:3]}INT.V_{name}{v}" for v in ("", *framework.VIEW_VARIANTS)]


def is_query(sql: str) -> bool:
    return isinstance(parse(sql), exp.Query)


def setup(conn: oracledb.Connection, run: str, ops: list[dict]) -> tuple[dict[str, str], set]:
    """Noms du bac a sable des tables ecrites et des vues d'interface citees ; copies des
    cibles qui existent (vides si leur premiere operation est un SELECT) ; vues recreees.
    Renvoie les noms et les tables du bac a sable deja creees."""
    first: dict[str, str] = {}
    for op in ops:
        first.setdefault(key(op), op["operation"])
    names = {table: sandbox_name(run, table) for table in first}
    existing = set()
    for table, sql in first.items():
        run_sql(conn, f"DROP TABLE IF EXISTS {names[table]} PURGE")
        if run_sql(conn, EXISTS, where(table))[0][0]:
            empty = " WHERE 1 = 0" if is_query(sql) else ""
            run_sql(conn, f"CREATE TABLE {names[table]} AS SELECT * FROM {table}{empty}")
            existing.add(names[table])
    text = "\n".join(op["operation"] for op in ops)
    views = {}
    for view in chain(*map(interface_views, first)):
        if qualified([view]).search(text) and (rows := run_sql(conn, VIEW_TEXT, where(view))):
            views[view] = rows[0][0]
    names |= {view: sandbox_name(run, view) for view in views}
    for view, body in views.items():
        run_sql(conn, f"CREATE OR REPLACE VIEW {names[view]} AS\n{redirect(body, names)}")
    return names, existing


def line_of(statement: str, prefix: str, offset: int) -> int | None:
    """Ligne de l'operation ou pointe l'`offset` d'une erreur Oracle dans `statement`, qui
    commence par `prefix` ; None sans offset (erreur d'execution, pas d'analyse)."""
    return statement[:offset].count("\n") + 1 - prefix.count("\n") if offset > 0 else None


def execute_flow(conn: oracledb.Connection, run: str, ops: list[dict], date_: str) -> dict:
    """Les operations dans l'ordre, sous le prefixe `run` ; a la premiere erreur, s'arrete et
    nomme l'operation et sa ligne. `durees` : secondes par operation."""
    try:
        names, existing = setup(conn, run, ops)
    except (RejectedSQL, oracledb.DatabaseError) as err:
        return {"erreur": f"preparation du bac a sable : {err}", "durees": []}
    durations: list[float] = []
    for nr, op in enumerate(ops, 1):
        target, label = names[key(op)], f"operation {nr} ({key(op)})"
        prefix, sql = "", op["operation"]
        try:
            sql = redirect(render(sql, date_), names).rstrip().removesuffix(";")
            if is_query(sql):
                into = "INSERT INTO {}\n" if target in existing else "CREATE TABLE {} AS\n"
                prefix = into.format(target)
            start = time.monotonic()
            run_sql(conn, prefix + sql)
        except (ValueError, RejectedSQL) as err:
            return {"erreur": f"{label} : {err}", "durees": durations}
        except oracledb.DatabaseError as err:
            error = err.args[0]
            line = line_of(prefix + sql, prefix, error.offset)
            at = f", ligne {line}" if line else ""
            return {"erreur": f"{label}{at} : {error.message}", "durees": durations}
        durations.append(round(time.monotonic() - start, 2))
        existing.add(target)
    return {"erreur": None, "durees": durations, "duree": round(sum(durations), 2)}


# --- compare ---


def finals(ops: list[dict]) -> list[str]:
    """Les tables finales : les cibles hors des schemas `*STG`."""
    return [t for t in dict.fromkeys(map(key, ops)) if not t.partition(".")[0].endswith("STG")]


def columns(conn: oracledb.Connection, table: str) -> tuple[list[str], list[str]]:
    """Colonnes comparables d'une table, et ses colonnes LOB (ni GROUP BY, ni MINUS)."""
    rows = run_sql(conn, COLUMNS, where(table))
    return [c for c, t in rows if t not in LOBS], [c for c, t in rows if t in LOBS]


def diff_sql(left: str, right: str, cols: list[str]) -> str:
    """Lignes de chaque table, puis lignes distinctes (avec leur nombre d'occurrences) de l'une
    absentes de l'autre : un multiensemble, compare dans Oracle sans rien rapatrier."""
    if cols:
        quoted = ", ".join(f'"{c}"' for c in cols)
        a, b = (GROUPED.format(cols=quoted, table=t) for t in (left, right))
    else:
        a, b = (f"SELECT COUNT(*) FROM {t}" for t in (left, right))
    return DIFF.format(left=left, right=right, a=a, b=b)


def diff(conn: oracledb.Connection, left: str, right: str, cols: list[str]) -> dict:
    [(n_left, n_right, missing, extra)] = run_sql(conn, diff_sql(left, right, cols))
    return {"lignes": [n_left, n_right], "absentes": missing, "en_trop": extra}


def same(d: dict) -> bool:
    return not d.get("erreur") and d["absentes"] == d["en_trop"] == 0


def ignored_columns(conn: oracledb.Connection, table: str) -> list[str]:
    """Colonnes non comparees : les LOB, et celles qui different entre REF et REF2 (SYSDATE,
    sequence, date de chargement)."""
    ref, ref2 = sandbox_name("REF", table), sandbox_name("REF2", table)
    cols, lobs = columns(conn, ref)
    if same(diff(conn, ref, ref2, cols)):
        return lobs
    return lobs + [c for c in cols if not same(diff(conn, ref, ref2, [c]))]


def compare(conn: oracledb.Connection, table: str, ignored: list[str]) -> dict:
    """La table finale de la reecriture (NEW) contre celle de la version actuelle (REF)."""
    ref, new = sandbox_name("REF", table), sandbox_name("NEW", table)
    cols = [c for c in columns(conn, ref)[0] if c not in ignored]
    if missing := sorted(set(cols) - set(chain(*columns(conn, new)))):
        return {"table": table, "erreur": f"colonne(s) absente(s) : {', '.join(missing)}"}
    try:
        return {"table": table, **diff(conn, ref, new, cols)}
    except oracledb.DatabaseError as err:
        return {"table": table, "erreur": f"comparaison impossible : {err.args[0].message}"}


def size(ops: list[dict]) -> dict:
    """Taille d'une version : operations, tables de staging (cibles des schemas `*STG`), noeuds
    de l'arbre sqlglot, insensibles a la mise en forme, contrairement aux lignes."""
    return {
        "operations": len(ops),
        "staging": len({t for t in map(key, ops) if t.partition(".")[0].endswith("STG")}),
        "noeuds": sum(len(list(parse(op["operation"]).walk())) for op in ops),
    }


def measure(conn: oracledb.Connection, rewrite: list[dict], date_: str, reference: dict) -> dict:
    """Execute la reecriture (NEW), puis compare ses tables finales a celles de REF."""
    result = execute_flow(conn, "NEW", rewrite, date_)
    if result["erreur"]:
        return result
    written = set(map(key, rewrite))
    result["tables"] = [
        compare(conn, t, cols) if t in written else {"table": t, "erreur": "table non produite"}
        for t, cols in reference["ignorees"].items()
    ]
    return result | {"taille": size(rewrite)}


# --- format ---


def _report(result: dict, reference: dict, essai: int) -> str:
    """Ce que `try_flow` rend au modele : l'erreur, ou le resultat, la duree et la taille."""
    head = f"Essai {essai} sur {MAX_TRIES}."
    if result["erreur"]:
        return f"{head} Echec, {result['erreur']}. Corriger, puis relancer try_flow."
    lines = [head]
    if differs := [t for t in result["tables"] if not same(t)]:
        lines.append("Resultat different de la version actuelle :")
        lines += [f"- {t['table']} : {t.get('erreur') or _gap(t)}" for t in differs]
    else:
        lines.append("Resultat identique a la version actuelle.")
    if skipped := [f"{t}.{c}" for t, cols in reference["ignorees"].items() for c in cols]:
        lines.append(f"Non comparees (LOB, ou variables d'une execution a l'autre) : "
                     f"{', '.join(skipped)}.")  # fmt: skip
    first, second = reference["durees"]
    new, old = result["taille"], reference["taille"]
    lines += [
        f"Duree : {result['duree']} s (actuelle : {first} s, puis {second} s).",
        f"Taille : {new['operations']} operation(s) (actuelle : {old['operations']}), "
        f"{new['staging']} table(s) de staging ({old['staging']}), "
        f"{new['noeuds']} noeuds sqlglot ({old['noeuds']}).",
    ]
    return "\n".join(lines)


def _gap(t: dict) -> str:
    return (
        f"{t['lignes'][1]} ligne(s) (actuelle : {t['lignes'][0]}), {t['absentes']} ligne(s) "
        f"distincte(s) de l'actuelle absente(s), {t['en_trop']} en trop"
    )


def _message(chain_name: str, name: str, date_: str, ops: list[dict]) -> str:
    """Le message a l'agent : le flux et ses operations actuelles."""
    blocks = [
        f"### Operation {nr} : {key(op)}\n\n```sql\n{op['operation'].strip()}\n```"
        for nr, op in enumerate(ops, 1)
    ]
    head = f"Flux {name} de la chaine {chain_name}, teste avec #PNDATE# = {date_}."
    return f"{head}\n\nSes operations actuelles, dans l'ordre :\n\n" + "\n\n".join(blocks)


# --- cli ---


def main() -> None:
    parser = argparse.ArgumentParser(prog="vivia-optimize", description=__doc__)
    parser.add_argument("flux", help="le flux, ou CHAINE.FLUX s'il est dans plusieurs chaines")
    parser.add_argument("--model", default=settings.BENCH_MODEL, help="le modele qui reecrit")
    parser.add_argument(
        "--try", dest="rewrite", type=Path, help="reecriture JSON a mesurer, sans agent"
    )
    args = parser.parse_args()

    chain_name, _, name = args.flux.upper().rpartition(".")
    chain_name, ops = flow(name, chain_name or None)
    date_ = pndate(frequency(chain_name, name), date.today())
    print(f"> {chain_name}.{name} : {len(ops)} operation(s), #PNDATE# = {date_}, "
          f"bac a sable {sandbox_schema()}")  # fmt: skip
    tries: list[dict] = []
    with sandbox() as conn:
        runs = [execute_flow(conn, run, ops, date_) for run in ("REF", "REF2")]
        if failed := next((r["erreur"] for r in runs if r["erreur"]), None):
            raise SystemExit(f"la version actuelle echoue dans le bac a sable : {failed}")
        reference = {
            "durees": [r["duree"] for r in runs],
            "taille": size(ops),
            "ignorees": {t: ignored_columns(conn, t) for t in finals(ops)},
        }

        def try_flow(arguments: dict) -> str:
            rewrite = arguments.get("operations")
            if not isinstance(rewrite, list) or not rewrite or not all(map(_complete, rewrite)):
                return f"Attendu : une liste non vide d'operations ({', '.join(OP_KEYS)})."
            if len(tries) == MAX_TRIES:
                return f"Plus d'essai ({MAX_TRIES} faits) : conclure avec le dernier."
            result = measure(conn, rewrite, date_, reference)
            tries.append({"operations": rewrite, "resultat": result})
            return _report(result, reference, len(tries))

        answer = None
        if args.rewrite:
            print(try_flow({"operations": json.loads(args.rewrite.read_text(encoding="utf-8"))}))
        else:
            extra: dict[str, harness.Local] = {"try_flow": (TRY_FLOW, try_flow)}
            message = _message(chain_name, name, date_, ops)
            prompt = PROMPT.read_text(encoding="utf-8")
            answer = harness.ask(message, args.model, prompt, extra=extra)
            print(answer["reponse"])

    # La version actuelle et la derniere reecriture essayee au format de --try (un essai a la
    # main part de l'une ou de l'autre), un .sql par operation, et tout ce qui a ete mesure.
    out = RUNS / f"{name}-{datetime.now():%Y%m%d-%H%M%S}"
    out.mkdir(parents=True, exist_ok=True)
    last = tries[-1]["operations"] if tries else []
    for file, version in (("actuelle.json", ops), ("reecriture.json", last)):
        text = json.dumps(version, ensure_ascii=False, indent=2)
        (out / file).write_text(text, encoding="utf-8")
    for nr, op in enumerate(last, 1):
        (out / f"{nr:02d}_{key(op)}.sql").write_text(op["operation"], encoding="utf-8")
    model = None if args.rewrite else args.model
    report = {"flux": f"{chain_name}.{name}", "pndate": date_, "modele": model}
    report |= {"reference": reference, "essais": tries, "agent": answer}
    text = json.dumps(report, ensure_ascii=False, indent=2)
    (out / "rapport.json").write_text(text, encoding="utf-8")
    print(f"\n{out}")


def _complete(op: object) -> bool:
    return isinstance(op, dict) and all(isinstance(op.get(k), str) for k in OP_KEYS)


if __name__ == "__main__":
    main()
