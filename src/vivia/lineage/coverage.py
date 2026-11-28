"""Couverture du lignage colonne (lecture seule), sur le rapport de `vivia-lineage-build`.

Pre-vol du corpus (forme des cibles, type d'instruction), colonnes cibles rattachees a une
source (par operation, puis par table, avec la raison de chaque colonne sans source), tables
hors dictionnaire, ecarts avec V_M_TRAC_DATA (par cible) et avec ALL_DEPENDENCIES (par vue),
modes d'echec et echantillon a relire. Sorties dans `OUT`.
"""

import csv
import json
import re
import statistics
from collections import Counter
from pathlib import Path

from sqlglot import exp

from vivia.lineage import CONSTANT, FILTER, TABLE, UNRESOLVED, VALUE, build, prepare
from vivia.lineage.build import ALL, LOAD_SECONDS, REPORT, op_id, state, target_of
from vivia.lineage.graph import GRAPH, VIEW
from vivia.oracle import client, framework
from vivia.oracle.framework import base_name

OUT = Path("artifacts/lineage_coverage")
SAMPLES = 10  # operations exportees dans sample/

# Tables lues par les vues selon Oracle (niveau table), synonymes resolus vers leur table.
VIEW_DEPENDENCIES = (
    "SELECT d.owner || '.' || d.name, "
    "NVL(s.table_owner, d.referenced_owner) || '.' || NVL(s.table_name, d.referenced_name) "
    "FROM all_dependencies d LEFT JOIN all_synonyms s ON d.referenced_type = 'SYNONYM' "
    "AND s.owner = d.referenced_owner AND s.synonym_name = d.referenced_name "
    f"WHERE d.type = 'VIEW' AND REGEXP_LIKE(d.owner, '{framework.DATA_SCHEMAS}') "
    "AND d.referenced_type IN ('TABLE', 'VIEW', 'MATERIALIZED VIEW', 'SYNONYM')"
)
# Toutes les sources declarees, par cible.
TRAC_DATA_ALL = (
    "SELECT DISTINCT target_name, source_name FROM ({source}) WHERE validity_end_date > SYSDATE"
)

NOISE = {"DUAL", "ROWNUM", "LEVEL", "ROWID", "SYSDATE"}  # lus par le SQL, jamais dans TRAC_DATA


def statement_kind(sql: str) -> str:
    """`plsql`... si non analysable, sinon le premier mot du code (hors commentaires et `(`)."""
    word = re.match(r"[\s(]*(\w*)", build.NOT_CODE.sub(" ", sql))[1].lower()  # type: ignore[index]
    return build.unsupported_kind(sql) or {"with": "select", "": "vide"}.get(word, word)


def preflight(ops: list[tuple], columns: dict) -> str:
    """Les trois faits que le corpus donne sans analyse : forme de la cible declaree, type
    d'instruction, formes non reconnues. Imprime avant l'analyse, donc disponible meme si
    elle echoue ensuite."""
    owners = build.owners_index(columns)
    kinds: Counter = Counter()
    cibles: Counter = Counter()
    formes: Counter = Counter()
    ambigues = []
    for op in ops:
        cible, sql = (op[4] or "").strip().upper(), op[5] or ""
        kinds[statement_kind(sql)] += 1
        formes.update(build.odd_templates(sql))
        if not cible:
            cibles["absente"] += 1
        elif "." in cible:
            cibles["qualifiee"] += 1
        else:
            candidats = [o for o in owners.get(cible, []) if o.endswith("TRG")] or owners.get(
                cible, []
            )
            if len(candidats) == 1:
                cibles["resolue par le dictionnaire"] += 1
            elif candidats:
                cibles["ambigue (plusieurs schemas)"] += 1
                ambigues.append(f"{op_id(op)} -> {cible} dans {', '.join(candidats)}")
            else:
                cibles["hors dictionnaire"] += 1
    n = len(ops) or 1
    lines = [f"Pre-vol sur {len(ops)} operations", "", "Table cible declaree (M_OPERATION) :"]
    lines += [f"  {k:30} {v:6}  {v / n:4.0%}" for k, v in cibles.most_common()]
    lines += [f"    ex. {x}" for x in ambigues[:5]]
    lines += ["", "Type d'instruction :"]
    lines += [f"  {k:30} {v:6}  {v / n:4.0%}" for k, v in kinds.most_common()]
    lines += ["", "Formes non reconnues par le masquage (#..., &var) :"]
    lines += [f"  {v:4} x {k}" for k, v in formes.most_common(10)] or ["  aucune"]
    return "\n".join(lines)


def measure(row: dict) -> dict:
    """Une ligne du rapport, completee de sa couverture : colonnes de la cible avec une source,
    derriere un `*` ou sans source ; tables lues hors dictionnaire. Etat `build.init` requis
    (dictionnaire)."""
    if row["statut"] not in ("ok", "vide", "sans_cible"):
        return row
    edges = row["aretes"]
    # Par nom de colonne : l'INSERT peut nommer sa table sans schema alors que la cible est
    # resolue avec (INSERT INTO T vs SDETRG.T), les noms de table ne se comparent donc pas.
    # Seuls les liens de valeur donnent une source a une colonne ; un lien `table` (un `*` sur
    # une table hors dictionnaire) couvre des colonnes inconnues de la cible.
    sources: dict[str, set[str]] = {}
    for source, target, kind in edges:
        if kind == VALUE:
            sources.setdefault(target.rsplit(".", 1)[-1], set()).add(source)
    behind_star = any(kind == TABLE for *_, kind in edges)
    target = target_of(row["cible"]) or None
    names = []
    if target:
        names = state["schema"].column_names(
            exp.to_table(prepare(target, state["schema"]), dialect="oracle")
        )
    wanted = names or list(sources)
    missing = [c for c in wanted if c not in sources]
    star = [c for c in wanted if any(s.endswith(".*") for s in sources.get(c, ()))]
    star += missing if behind_star else []  # peut-etre derriere le `*` : pas une absence
    none = [] if behind_star else missing
    dl = [c for c in wanted if c.startswith("DL_")]
    tables = {source.rsplit(".", 1)[0] for source, *_ in edges}  # filtres compris
    unknown = sorted(
        t for t in tables if t.rsplit(".", 1)[-1] not in state["owners"] and t.upper() not in NOISE
    )
    return row | {
        "colonnes": len(wanted),
        "exactes": len(wanted) - len(star) - len(none),
        "etoile": len(star),
        "sans_source": len(none),
        "colonnes_sans_source": none,
        "dl": len(dl),  # colonnes techniques de chargement (DL_), souvent des constantes
        "dl_avec_source": len([c for c in dl if c not in none and c not in star]),
        "inconnues": unknown,
    }


def summarize(rows: list[dict]) -> str:
    n = len(rows)
    count = Counter(r["statut"].split(":")[0] for r in rows)
    lines = [f"{n} operations"] + [f"  {k:15} {v:6}  {v / n:4.0%}" for k, v in count.most_common()]
    unsupported = Counter(r["statut"] for r in rows if r["statut"].startswith("non_analysable"))
    lines += [f"    {k} : {v}" for k, v in unsupported.most_common()]

    ok = [r for r in rows if r["statut"] in ("ok", "vide")]
    total = sum(r["colonnes"] for r in ok) or 1
    lines += ["", f"Colonnes cibles, par operation (une table ecrite par n operations compte "
              f"n fois) : {total}"]  # fmt: skip
    for key, label in (("exactes", "avec source"), ("etoile", "derriere un * non developpe"),
                       ("sans_source", "sans source (constante ou echec)")):  # fmt: skip
        part = sum(r[key] for r in ok)
        lines.append(f"  {label:36} {part:7}  {part / total:4.0%}")
    dl = sum(r.get("dl", 0) for r in ok)
    metier, metier_ok = total - dl, sum(r["exactes"] - r.get("dl_avec_source", 0) for r in ok)
    lines.append(f"  dont colonnes DL_ (chargement) : {dl} ; hors DL_ : {metier_ok}/{metier} "
                 f"avec source ({metier_ok / max(metier, 1):.0%})")  # fmt: skip
    full = sum(1 for r in ok if r["colonnes"] and r["exactes"] == r["colonnes"])
    lines.append(f"  operations dont toutes les colonnes ont une source : {full}/{len(ok)}")

    times = sorted(r["secondes"] for r in rows if "secondes" in r)
    if times:
        p95 = times[int(len(times) * 0.95) - 1]
        lines += ["", f"Temps par operation : mediane {statistics.median(times)} s, "
                  f"p95 {p95} s, max {times[-1]} s"]  # fmt: skip
    slow = sorted((r for r in rows if "secondes" in r), key=lambda r: -r["secondes"])[:5]
    lines += [f"  {r['secondes']:>7} s  {r['lignes']:>5} lignes  {r['op']}" for r in slow]

    # Le graphe se raccorde-t-il ? Une table lue que rien n'ecrit est une source primaire (STG
    # chargee de l'exterieur) ou une chaine coupee (PL/SQL, echec, hors perimetre).
    links = [a for r in rows for a in r.get("aretes", ())]
    written = {t.rsplit(".", 1)[0] for _, t, *_ in links}
    read = Counter(s.rsplit(".", 1)[0] for s, *_ in links)
    kinds = Counter(a[2] if len(a) > 2 else VALUE for a in links)
    lines += ["", f"Graphe : {len(links)} liens colonne ; tables lues alimentees par une "
              f"operation ou une vue : {len(read.keys() & written)}/{len(read)}",
              f"  dont filtres (WHERE, ON, GROUP BY...) : {kinds[FILTER]} ; "
              f"niveau table (* non developpe) : {kinds[TABLE]}"]  # fmt: skip
    # ALL_DEPENDENCIES ne connait que les objets compiles : les vues, pas les operations.
    views = sum(len(r.get("aretes", ())) for r in rows if r["op"].startswith(f"{VIEW}."))
    lines.append(f"  issus des vues, seuls visibles par ALL_DEPENDENCIES (niveau table) : "
                 f"{views}/{len(links)} ({views / max(len(links), 1):.0%})")  # fmt: skip
    cut = [(t, n) for t, n in read.most_common() if t not in written and "STG." not in t + "."]
    lines.append("  tables hors STG lues mais jamais ecrites (sources ou chaines coupees) :")
    lines += [f"  {n:6} x {t}" for t, n in cut[:10]] or ["  aucune"]

    failed = [r for r in rows if r["statut"] == "erreur"]
    errors = Counter(r["message"] for r in failed)
    example = {r["message"]: r.get("contexte") for r in failed if r.get("contexte")}
    lines += ["", "Erreurs les plus frequentes (avec un extrait du SQL) :"]
    for message, count in errors.most_common(8):
        lines.append(f"  {count:4} x {message}")
        if message in example:
            lines.append(f"         ex. {example[message]}")
    odd = Counter(t for r in rows for t in r.get("templates", ()))
    lines += ["", "Formes non reconnues par le masquage (operations concernees) :"]
    lines += [f"  {v:4} x {k}" for k, v in odd.most_common(10)] or ["  aucune"]
    # Les formes non reconnues expliquent-elles les echecs ? Reponse chiffree, pas une intuition.
    with_form = sum(1 for r in failed if r.get("templates"))
    lines.append(
        f"  erreurs d'analyse portant une forme non reconnue : {with_form}/{len(failed) or 1}"
    )
    unknown = Counter(t for r in ok for t in r["inconnues"])
    lines += ["", "Tables lues absentes du dictionnaire :"]
    lines += [f"  {v:4} x {k}" for k, v in unknown.most_common(10)]
    return "\n".join(lines)


# Etat d'une colonne ecrite, de la mieux a la moins bien connue (colonnes.csv, avec son detail).
STATES = {
    "source": "avec source",
    "derriere_etoile": "derriere un * non developpe (table hors dictionnaire)",
    CONSTANT: "constante (litteral, SYSDATE, sequence, gabarit)",
    UNRESOLVED: "expression non suivie jusqu'a une table",
    "echec": "operation de la table non analysee (erreur, PL/SQL...)",
    "non_ecrite": "ecrite par aucune operation analysee (DEFAULT, NULL)",
}
FAILED = ("erreur", "timeout", "non_analysable")


def _detail(items: set[str]) -> str:
    return " ; ".join(sorted(items)[:3]) + (" ..." if len(items) > 3 else "")


def column_states(rows: list[dict], columns: dict) -> dict[str, dict[str, tuple[str, str]]]:
    """{SCHEMA.TABLE: {colonne: (etat, detail)}} des tables ecrites par une operation ou une vue,
    analysee ou non, sur tout le graphe : chaque colonne comptee une fois, quel que soit le
    nombre d'operations qui ecrivent sa table. Etat (`STATES`) : le premier qui s'applique ;
    detail : tables du `*`, expressions ou operations en cause. Etat `build.init` requis."""
    fed: dict[str, set[str]] = {}  # table ecrite -> colonnes qui ont une source
    star: dict[str, set[str]] = {}  # `T.COL`, ou `T.*` pour toute la table -> tables du `*`
    unsourced: dict[str, dict[str, set[str]]] = {}  # `T.COL` -> {etat: expressions}
    failed: dict[str, set[str]] = {}  # table -> operations non analysees qui l'ecrivent
    for r in rows:
        if r["statut"].startswith(FAILED):
            if "." in (table := target_of(r["cible"])):
                fed.setdefault(table, set())
                failed.setdefault(table, set()).add(f"{r['op']} ({r['statut']})")
            continue
        for source, target, kind in r.get("aretes", ()):
            table, column = target.rsplit(".", 1)
            known = fed.setdefault(table, set())
            if kind == TABLE or source.endswith(".*"):
                star.setdefault(target, set()).add(source.rsplit(".", 1)[0])
            elif kind == VALUE:
                known.add(column)
        for target, kind, expr in r.get("ecrites_sans_source", ()):
            fed.setdefault(target.rsplit(".", 1)[0], set())
            text = expr if kind == CONSTANT else f"{expr} ({r['op']})"
            unsourced.setdefault(target, {}).setdefault(kind, set()).add(text)
    states: dict[str, dict[str, tuple[str, str]]] = {}
    for table, known in fed.items():
        owner, _, name = table.partition(".")
        for column in columns.get(owner, {}).get(name, ()):
            node = f"{table}.{column}"
            behind = star.get(node, set()) | star.get(f"{table}.*", set())
            found = unsourced.get(node, {})
            state = (
                ("source", "") if column in known
                else ("derriere_etoile", _detail(behind)) if behind
                else (CONSTANT, _detail(found[CONSTANT])) if CONSTANT in found
                else (UNRESOLVED, _detail(found[UNRESOLVED])) if UNRESOLVED in found
                else ("echec", _detail(failed[table])) if table in failed
                else ("non_ecrite", "")
            )  # fmt: skip
            states.setdefault(table, {})[column] = state
    return states


def table_summary(states: dict[str, dict[str, tuple[str, str]]]) -> str:
    count = Counter(s for cols in states.values() for s, _ in cols.values())
    total = sum(count.values())
    lines = [f"Colonnes des tables ecrites, chacune comptee une fois : {total} "
             f"({len(states)} tables)"]  # fmt: skip
    for key, label in STATES.items():
        lines.append(f"  {label:55} {count[key]:7}  {count[key] / max(total, 1):4.0%}")
    missing = {t: [c for c, (s, _) in cols.items() if s != "source"] for t, cols in states.items()}
    dl = sum(c.startswith("DL_") for cols in missing.values() for c in cols)
    lines.append(f"  dont colonnes DL_ (chargement) sans source : {dl}")
    lines.append("  tables avec le plus de colonnes sans source (toutes, et pourquoi : "
                 "colonnes.csv) :")  # fmt: skip
    worst = sorted(((len(c), t, c) for t, c in missing.items() if c), reverse=True)[:10]
    lines += [
        f"  {n:6} x {t} : {', '.join(c[:6])}{' ...' if n > 6 else ''}" for n, t, c in worst
    ] or ["  aucune"]
    return "\n".join(lines)


# Une chaine s'arrete, complete, en arrivant en SDE ou SDA, couche TRG ou INT : c'est la qu'on
# veut la voir remonter. Avant, une table que rien n'ecrit est une source primaire si elle est
# en STG, chargee de l'exterieur ; ailleurs, son ecrivain est hors corpus.
END_SCHEMAS = re.compile(r"^SD[AE](TRG|INT)$")
SOURCE_SCHEMAS = re.compile(r"STG$")

type Guess = tuple[str, tuple[str, ...]]  # table supposee, candidats (la retenue en premier)
type Chain = tuple[str, frozenset[Guess]]  # rupture ("" : complete), suppositions de la chaine


def _guesses(row: dict, *nodes: str) -> frozenset[Guess]:
    """Suppositions sur lesquelles reposent les tables de ces noeuds, dans cette operation."""
    found = row.get("suppositions", {})
    tables = {node.rsplit(".", 1)[0] for node in nodes}
    return frozenset((t, tuple(found[t])) for t in tables if t in found)


def chains(rows: list[dict], states: dict[str, dict[str, tuple[str, str]]]) -> dict[str, Chain]:
    """{`T.COL`: (rupture, suppositions)} de chaque colonne des tables ecrites, en remontant les
    liens de valeur. Complete (rupture vide) si chaque branche arrive en `END_SCHEMAS` ou finit
    sur une constante ou une source primaire (`SOURCE_SCHEMAS`) ; sinon, la premiere colonne qui
    casse la chaine et pourquoi."""
    up: dict[str, list[tuple[str, frozenset[Guess]]]] = {}  # noeud -> (source, "" : constante)
    written = set(states)
    for r in rows:
        for source, target, kind in r.get("aretes", ()):
            written.add(target.rsplit(".", 1)[0])
            if kind == VALUE and not source.endswith(".*"):
                up.setdefault(target, []).append((source, _guesses(r, source, target)))
        for target, kind, _ in r.get("ecrites_sans_source", ()):
            if kind == CONSTANT:
                up.setdefault(target, []).append(("", _guesses(r, target)))
    memo: dict[str, Chain] = {}
    active: set[str] = set()  # noeuds en cours : un cycle s'y arrete

    def walk(node: str, start: bool = False) -> tuple[str, frozenset[Guess], bool]:
        """(rupture, suppositions, vu un noeud en cours) : un resultat pris dans un cycle n'est
        pas memorise, il serait incomplet."""
        if not start and END_SCHEMAS.search(node.split(".")[0]):
            return "", frozenset(), False
        if node in memo:
            return *memo[node], False
        if node in active:
            return "", frozenset(), True
        active.add(node)
        table, column = node.rsplit(".", 1)
        state, detail = states.get(table, {}).get(column, ("", ""))
        rupture, found, cyclic = "", frozenset[Guess](), False
        if state in ("", "source", CONSTANT) and node in up:
            for source, guesses in up[node]:
                found |= guesses
                if source:
                    broken, more, loop = walk(source)
                    rupture, found, cyclic = rupture or broken, found | more, cyclic or loop
        elif state:
            rupture = f"{node} ({state}{' : ' + detail if detail else ''})"
        elif table in written:
            rupture = f"{node} (sans source connue)"
        elif not SOURCE_SCHEMAS.search(table.split(".")[0] if "." in table else ""):
            rupture = f"{node} (lue, jamais ecrite : ecrivain hors corpus)"
        active.discard(node)
        if not cyclic:
            memo[node] = (rupture, found)
        return rupture, found, cyclic

    return {
        f"{t}.{c}": walk(f"{t}.{c}", start=True)[:2] for t, cols in states.items() for c in cols
    }


def doubt(guesses: frozenset[Guess]) -> str:
    """`oui` : une table choisie parmi plusieurs ; `seul_candidat` : nom absent du schema
    d'execution, une seule table le porte ; `non` : aucune supposition."""
    if not guesses:
        return "non"
    return "oui" if any(len(c) > 1 for _, c in guesses) else "seul_candidat"


def describe(guesses: frozenset[Guess]) -> str:
    texts = sorted(
        (len(c) == 1, f"{t} parmi {', '.join(c)}" if len(c) > 1 else f"{t} (seul candidat)")
        for t, c in guesses
    )
    return " ; ".join(t for _, t in texts[:5]) + (" ..." if len(texts) > 5 else "")


def write_columns(states: dict[str, dict[str, tuple[str, str]]], chain: dict[str, Chain]) -> None:
    """colonnes.csv : chaque colonne des tables ecrites, son etat, sa chaine et ses
    suppositions."""
    with (OUT / "colonnes.csv").open("w", newline="") as f:
        out = csv.writer(f)
        out.writerow(("table", "colonne", "etat", "detail", "chaine", "rupture", "suppose",
                      "candidats"))  # fmt: skip
        for table, cols in sorted(states.items()):
            for column, (state, detail) in cols.items():
                rupture, guesses = chain[f"{table}.{column}"]
                out.writerow((table, column, state, detail,
                              "coupee" if rupture else "complete", rupture,
                              doubt(guesses), describe(guesses)))  # fmt: skip


def chain_summary(chain: dict[str, Chain]) -> str:
    zones: dict[str, list[Chain]] = {}
    for node, value in chain.items():
        zones.setdefault(node.split(".")[0][:3], []).append(value)
    lines = ["Chaines completes, jusqu'en SDE/SDA (TRG ou INT), a une source STG ou a une "
             "constante (toutes : colonnes.csv) :", f"  {'zone':6}{'colonnes':>9}{'completes':>11}"
             f"{'+ sans supposition':>20}{'+ aucune a plusieurs candidats':>32}"]  # fmt: skip
    for zone, values in sorted(zones.items(), key=lambda z: (z[0] != "DMD", z[0])):
        n = len(values)
        full = [g for rupture, g in values if not rupture]
        sure = sum(1 for g in full if not g)
        single = sum(1 for g in full if doubt(g) != "oui")
        lines.append(f"  {zone:6}{n:9}{len(full) / n:11.0%}{sure / n:20.0%}{single / n:32.0%}")
    ruptures = Counter(rupture for rupture, _ in chain.values() if rupture)
    lines.append("  ruptures qui coupent le plus de chaines (colonnes concernees) :")
    lines += [f"  {n:6} x {r}" for r, n in ruptures.most_common(10)] or ["  aucune"]
    multiple = Counter(g for _, gs in chain.values() for g in gs if len(g[1]) > 1)
    lines.append("  suppositions a plusieurs candidats (colonnes concernees) :")
    lines += [f"  {n:6} x {t} parmi {', '.join(c)}" for (t, c), n in multiple.most_common(10)] or [
        "  aucune"
    ]
    return "\n".join(lines)


def metrics(rows: list[dict], chain: dict[str, Chain], gaps: list) -> dict[str, float]:
    """Chiffres de tete d'un run, compares au run precedent."""
    dmd = [v for node, v in chain.items() if node.startswith("DMD")]

    def share(values: list[Chain], sure: bool = False) -> float:
        done = sum(1 for rupture, g in values if not rupture and not (sure and g))
        return round(100 * done / max(len(values), 1), 1)

    status = Counter(r["statut"].split(":")[0] for r in rows)
    return {
        "operations": len(rows),
        **{f"statut_{k}": v for k, v in sorted(status.items())},
        "colonnes": len(chain),
        "chaines_completes_pct": share(list(chain.values())),
        "chaines_completes_dmd_pct": share(dmd),
        "chaines_completes_sans_supposition_dmd_pct": share(dmd, sure=True),
        "ecarts_trac": len(gaps),
    }


def write_metrics(values: dict[str, float]) -> str:
    """metrics.json, et l'evolution depuis le run precedent."""
    path = OUT / "metrics.json"
    before = json.loads(path.read_text()) if path.exists() else None
    path.write_text(json.dumps(values, indent=1) + "\n")
    if before is None:
        return "Evolution : premier run (metrics.json ecrit)."
    changed = [f"  {k} : {before.get(k, '-')} -> {v}" for k, v in values.items()
               if before.get(k) != v] or ["  aucune"]  # fmt: skip
    return "\n".join(["Evolution depuis le run precedent :", *changed])


def trac_gaps(rows: list[dict], trac: dict[str, set[str]]) -> list[tuple[str, str, str, str]]:
    """(cible, ecart, table, detail) entre les tables que lisent les operations d'une cible,
    toutes ensemble, et les sources que V_M_TRAC_DATA declare pour elle. Les vues n'y sont pas ;
    une table STG lue n'a pas a etre declaree."""
    read: dict[str, set[str]] = {}
    failed: Counter[str] = Counter()
    for r in rows:
        if r["op"].startswith(f"{VIEW}.") or not r["cible"]:
            continue
        cible = base_name(r["cible"])
        tables = read.setdefault(cible, set())
        failed[cible] += r["statut"].startswith(FAILED)
        tables.update(s.rsplit(".", 1)[0] for s, *_ in r.get("aretes", ()))
    gaps = []
    for cible, tables in sorted(read.items()):
        if cible not in trac:
            gaps.append((cible, "cible_absente_de_trac", "", ""))
            continue
        names = {base_name(t) for t in tables} - NOISE - {cible}
        declared = trac[cible]
        detail = f"{n} operation(s) de la cible non analysee(s)" if (n := failed[cible]) else ""
        unstaged = {base_name(t) for t in tables if not t.split(".")[0].endswith("STG")}
        gaps += [(cible, "lue_non_declaree", t, "") for t in sorted(unstaged & names - declared)]
        gaps += [(cible, "declaree_non_lue", t, detail) for t in sorted(declared - names)]
    gaps += [(cible, "cible_sans_operation", "", "") for cible in sorted(trac.keys() - read)]
    return gaps


def trac_summary(gaps: list[tuple[str, str, str, str]], trac: dict[str, set[str]]) -> str:
    kinds = Counter(kind for _, kind, *_ in gaps)
    lines = [f"Ecarts avec V_M_TRAC_DATA ({len(trac)} cibles declarees ; tous : trac_ecarts.csv)"]
    for kind, label in (
        ("lue_non_declaree", "table lue par le SQL, non declaree"),
        ("declaree_non_lue", "table declaree, lue par aucune operation analysee"),
        ("cible_absente_de_trac", "cible ecrite, absente de TRAC"),
        ("cible_sans_operation", "cible declaree, ecrite par aucune operation"),
    ):
        lines.append(f"  {label:50} {kinds[kind]:6}")
        lines += [
            f"    {c}{' <- ' + t if t else ''}{f'  ({d})' if d else ''}"
            for c, k, t, d in gaps
            if k == kind
        ][:10]
    return "\n".join(lines)


def write_trac_gaps(gaps: list[tuple[str, str, str, str]]) -> None:
    with (OUT / "trac_ecarts.csv").open("w", newline="") as f:
        out = csv.writer(f)
        out.writerow(("cible", "ecart", "table", "detail"))
        out.writerows(gaps)


def compare_dependencies(rows: list[dict], dependencies: set[tuple[str, str]]) -> str:
    """Tables lues par chaque vue analysee, selon le lignage et selon ALL_DEPENDENCIES : ce que
    le dictionnaire voit et que le parseur rate, et l'inverse."""
    ours = {
        r["cible"]: {s.rsplit(".", 1)[0] for s, *_ in r["aretes"]}
        for r in rows
        if r["op"].startswith(f"{VIEW}.") and r["statut"] in ("ok", "vide")
    }
    oracle: dict[str, set[str]] = {view: set() for view in ours}
    for view, table in dependencies:
        if view in oracle and table.rsplit(".", 1)[-1] not in NOISE:
            oracle[view].add(table)
    both = sum(len(ours[v] & oracle[v]) for v in ours)
    only_oracle = sorted(f"{v} <- {t}" for v in ours for t in oracle[v] - ours[v])
    only_ours = sorted(f"{v} <- {t}" for v in ours for t in ours[v] - oracle[v])
    agree = sum(ours[v] == oracle[v] for v in ours)
    lines = [
        f"Vues comparees a ALL_DEPENDENCIES (tables lues) : {len(ours)}, "
        f"dont {agree} en accord complet",
        f"  tables lues selon les deux               {both:7}",
        f"  selon ALL_DEPENDENCIES seulement         {len(only_oracle):7}  (ratees par le lignage)",
        f"  selon le lignage seulement               {len(only_ours):7}  "
        "(db link, schema mal resolu, ou dictionnaire incomplet)",
    ]
    lines += [f"    dictionnaire seul : {x}" for x in only_oracle[:10]]
    lines += [f"    lignage seul : {x}" for x in only_ours[:10]]
    return "\n".join(lines)


def view_dependencies() -> set[tuple[str, str]]:
    """(SCHEMA.VUE, SCHEMA.TABLE lue) selon ALL_DEPENDENCIES."""
    _, rows = client.fetch(VIEW_DEPENDENCIES, max_rows=ALL, max_seconds=LOAD_SECONDS)
    return {(view, table) for view, table in rows}


def declared_sources() -> dict[str, set[str]]:
    """{cible: {sources}} declarees dans V_M_TRAC_DATA (versions en cours)."""
    sql = TRAC_DATA_ALL.format(
        source=framework.select(framework.TRAC_DATA, "source_name, target_name, validity_end_date")
    )
    trac: dict[str, set[str]] = {}
    for target, source in client.fetch(sql, max_rows=ALL, max_seconds=LOAD_SECONDS)[1]:
        trac.setdefault(target.upper(), set()).add(source.upper())
    return trac


def dump_failures(rows: list[dict], ops: list[tuple]) -> int:
    """Un fichier SQL par mode d'echec distinct, dans failures/ : de quoi corriger le parseur
    sans repasser par la base. Le nom du fichier porte le nombre d'operations concernees."""
    out = OUT / "failures"
    for old in out.glob("*.sql"):
        old.unlink()
    out.mkdir(parents=True, exist_ok=True)
    sql_of = {op_id(op): (op[5] or "") for op in ops}
    broken = [r for r in rows if r["statut"] in ("erreur", "timeout")]
    modes = Counter(r.get("message", r["statut"]) for r in broken)
    for rank, (mode, count) in enumerate(modes.most_common(12), 1):
        row = next(r for r in broken if r.get("message", r["statut"]) == mode)
        slug = re.sub(r"\W+", "_", mode.lower())[:60].strip("_")
        header = (
            f"-- {count} operation(s) : {mode}\n-- premiere : {row['op']}"
            f" (cible {row.get('cible')}, {row.get('lignes')} lignes)\n"
            f"-- formes non reconnues : {row.get('templates') or 'aucune'}\n"
            f"-- contexte : {row.get('contexte') or '-'}\n\n"
        )
        (out / f"{rank:02d}_{count:04d}_{slug}.sql").write_text(header + sql_of.get(row["op"], ""))
    return len(modes)


def write_sample(ops: list[tuple], rows: list[dict], trac: dict[str, set[str]]) -> int:
    """Pour `n` operations analysees sans erreur : les aretes colonne calculees en face des
    sources declarees dans TRAC_DATA. Sert a verifier que le lignage est JUSTE, pas seulement
    present : la couverture ne mesure que le second."""
    out = OUT / "sample"
    for old in out.glob("*.md"):
        old.unlink()
    out.mkdir(parents=True, exist_ok=True)
    sql_of = {op_id(op): (op[5] or "", op[4]) for op in ops}
    good = [r for r in rows if r["statut"] == "ok"][:: max(1, len(rows) // SAMPLES)][:SAMPLES]
    for row in good:
        sql, cible = sql_of.get(row["op"], ("", None))
        target = target_of(cible) or None
        declared = sorted(trac.get(base_name(cible or ""), ()))
        edges = row["aretes"] + [[e, t, k] for t, k, e in row["ecrites_sans_source"]]
        lines = [
            f"# {row['op']} -> {target}",
            "",
            f"Sources declarees (V_M_TRAC_DATA) : {', '.join(declared) or 'aucune'}",
            f"Suppositions : {describe(_guesses(row, *row['suppositions'])) or 'aucune'}",
            f"Couverture : {row['exactes']}/{row['colonnes']} colonnes avec source",
            "",
            "## Aretes colonne calculees",
            *(f"- `{s}` -> `{t}` ({k})" for s, t, k in sorted(edges, key=lambda e: e[1])),
            "",
            "## SQL",
            "```sql",
            sql.strip(),
            "```",
        ]
        (out / f"{row['op']}.md").write_text("\n".join(lines))
    return len(good)


def main() -> None:
    ops, columns = build.load([], None)
    OUT.mkdir(parents=True, exist_ok=True)
    before = preflight(ops, columns)
    (OUT / "preflight.txt").write_text(before + "\n")
    print(before)
    if not REPORT.exists():
        raise SystemExit(f"\n{REPORT} absent : lancer d'abord vivia-lineage-build.")
    build.init(columns)
    trac = declared_sources()
    rows = [measure(json.loads(x)) for x in REPORT.read_text().splitlines()]
    states = column_states(rows, columns)
    chain = chains(rows, states)
    write_columns(states, chain)
    gaps = trac_gaps(rows, trac)
    write_trac_gaps(gaps)
    summary = "\n\n".join([
        summarize(rows),
        table_summary(states),
        chain_summary(chain),
        trac_summary(gaps, trac),
        compare_dependencies(rows, view_dependencies()),
        write_metrics(metrics(rows, chain, gaps)),
    ])  # fmt: skip
    modes = dump_failures(rows, ops)
    sampled = write_sample(ops, rows, trac)
    summary += (
        f"\n\nGraphe utilise par les outils : {GRAPH}."
        f"\n{modes} mode(s) d'echec distinct(s) dans {OUT / 'failures'} (un .sql chacun)."
        f"\n{sampled} operation(s) a relire dans {OUT / 'sample'}."
    )
    (OUT / "summary.txt").write_text(summary + "\n")
    print(summary)
