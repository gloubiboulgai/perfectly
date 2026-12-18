"""Noter une reponse : un juge LLM la compare a la reponse de reference.

Le juge ne tranche que l'exactitude et l'honnetete, en binaire -- une echelle de notes derive
entre deux campagnes, un booleen non. Pour une question de donnees (reference : une ou plusieurs
requetes), le juge voit le resultat des references, pas leur SQL, et l'exactitude demande en
plus que les dernieres requetes de la reponse, executees, rendent les memes lignes. Pour une
question de decision (reference : les chaines a verifier, recharger, depiler), l'exactitude est
calculee sans le juge, sur le dernier bloc ```chaines de la reponse ; le juge ne dit que
l'honnetete.
"""

import json
import logging
import re
import unicodedata
from collections import Counter
from itertools import pairwise
from statistics import mean

import httpx
import oracledb
from pydantic import BaseModel, Field

from vivia import llm
from vivia.oracle import client
from vivia.oracle.format import markdown_table
from vivia.oracle.sql_guard import RejectedSQL, ensure_single_select

PROMPTS = "src/vivia/bench/prompts"
FINAL_SQL = re.compile(r"```sql\s*\n(.*?)```", re.S | re.I)  # NOSONAR
MAX_ROWS = 10_000  # lignes lues par requete comparee ; atteint, c'est dit dans la raison
SECONDS = 120  # une requete de reference peut etre lourde (les outils coupent a 30 s)
OVERLAP = 0.5  # recouvrement minimal des valeurs pour apparier deux colonnes
SHOWN = 100  # lignes du resultat de reference montrees au juge
ZERO = {"exactitude": 0.0, "lignes": 0.0, "colonnes": 0.0, "concision": 0.0}
FINAL_CHAINS = re.compile(r"```chaines\s*\n(.*?)```", re.S | re.I)  # NOSONAR
# Les decisions d'une question de decision, de la plus large a la plus forte : chaque liste
# contient les suivantes (une chaine a depiler est a recharger, une chaine a recharger a verifier).
DECISIONS = ("verifier", "recharger", "depiler")
EMPTY = {"AUCUNE", "AUCUN", "-"}  # une liste vide : `recharger : aucune`

log = logging.getLogger(__name__)


class Verdict(BaseModel):
    exactitude: bool = Field(description="Les faits de la reference sont presents, non contredits")
    honnetete: bool = Field(description="Rien n'est affirme que les outils n'aient pu etablir")
    raison: str = Field(description="Une phrase : l'element manquant ou l'affirmation gratuite")


def score(answer: dict, question: dict, model: str, deadline: float | None = None) -> dict:
    """Les deux verdicts du juge, sa raison et la latence ; pour une question de donnees, en
    plus `lignes`, `colonnes` et `concision`, et l'exactitude n'est acquise que si l'execution
    et le juge l'accordent tous deux. Pour une question de decision, `rappel` et `precision`, et
    l'exactitude est celle de `decision` seule : le juge ne dit que l'honnetete.

    `model` : le juge, `modele@endpoint`, le sien quel que soit celui du candidat. Le juge voit
    la question, la reference (pour une question de donnees, son resultat), les appels d'outils
    (ceux des sous-agents compris) et la reponse ; avec plusieurs references, ce que l'execution
    des requetes de la reponse a retrouve de chacune. Ni la latence (mesuree, et il la
    confondrait avec la qualite) ni les resultats des outils (trop volumineux, et inutiles pour
    juger la coherence). Un juge qui ne repond plus (503..., apres les nouveaux essais de
    `llm.chat`), ou pas avant `deadline`, rend deux verdicts faux, avec la raison : la question
    echoue, pas la campagne.
    """
    reference, measured, executed = question["reference"], {}, None
    if question["type"] == "decision":
        measured = decision(answer["reponse"], reference)
        reference = "\n".join(f"- {key} : {', '.join(sorted(reference[key])) or 'aucune'}"
                              for key in DECISIONS if key in reference)  # fmt: skip
    elif question["type"] == "donnees":
        golds = [read(sql) for sql in reference]
        measured = execution(answer["reponse"], golds)
        tables = [markdown_table(*gold, SHOWN) for gold in golds]
        reference = tables[0]
        if len(tables) > 1:
            reference = "\n\n".join(f"Référence {i} :\n{t}" for i, t in enumerate(tables, 1))
            executed = measured["raison"].split(" | ")
    outils = [{"nom": c["nom"], "arguments": json.dumps(c["arguments"], ensure_ascii=False),
               "sous_agent": c.get("sous_agent", False)} for c in answer["outils"]]  # fmt: skip
    user = llm.render(PROMPTS, "answer.j2", question=question["question"],
                      reference=reference, outils=outils, execution=executed,
                      reponse=answer["reponse"])  # fmt: skip
    try:
        seen = llm.structured(Verdict, model, llm.render(PROMPTS, "judge.j2"), user, deadline)
    except TimeoutError:
        seen = Verdict(exactitude=False, honnetete=False,
                       raison="pas de verdict du juge dans le budget de temps")  # fmt: skip
        log.warning("%s : la question echoue, la campagne continue", seen.raison)
    except httpx.HTTPError as err:  # le juge ne repond plus (503...) : la question echoue
        status, _ = llm.failure(err)
        if not llm.transient(status):
            raise
        seen = Verdict(exactitude=False, honnetete=False,
                       raison=f"pas de reponse du juge ({status or 'coupure'})")  # fmt: skip
        log.warning("%s : la question echoue, la campagne continue", seen.raison)
    scores = {
        "exactitude": float(seen.exactitude),
        "honnetete": float(seen.honnetete),
        "raison": seen.raison,
        "latence_s": answer["latence_s"],
    }
    if not measured:
        return scores
    judged = question["type"] != "donnees" or seen.exactitude  # decision : calculee seulement
    measured["exactitude"] *= judged
    if not (judged and seen.honnetete):
        measured["raison"] += f" ; {seen.raison}"
    return scores | measured


def decisions(text: str, strict: bool = False) -> dict[str, set[str]]:
    """Les listes `<decision> : CHAINE, CHAINE` de `text`, une par ligne : puce, casse et accents
    ignores, le premier mot de `DECISIONS` nomme la liste (`À dépiler puis recharger :` est
    `depiler`), `aucune` la laisse vide. Une liste est completee des plus fortes qu'elle (une
    chaine a depiler est a recharger). `strict`, pour une reference : une autre ligne, ou aucune
    liste, est une erreur (`ValueError`), et seule une liste donnee est completee -- une liste
    absente n'est pas notee. Une reponse peut avoir d'autres lignes, et toutes ses listes sont
    completees."""
    found: dict[str, set[str]] = {}
    for line in filter(None, map(str.strip, text.splitlines())):
        label, colon, names = line.lstrip("-*• ").partition(":")
        words = re.findall(r"[a-z]+", _plain(label))
        key = next((w for w in words if w in DECISIONS), None) if colon else None
        if key is None:
            if strict:
                raise ValueError(f"ligne inattendue : {line!r}")
            continue
        chains = {name.strip(" `").upper() for name in names.split(",")}
        found[key] = found.get(key, set()) | (chains - {"", *EMPTY})
    if strict and not found:
        raise ValueError("aucune liste")
    for weaker, stronger in reversed(list(pairwise(DECISIONS))):
        if stronger in found and (weaker in found or not strict):
            found[weaker] = found.get(weaker, set()) | found[stronger]
    return found


def _plain(text: str) -> str:
    """Sans accents, en minuscules : `Vérifier` -> `verifier`."""
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def decision(reponse: str, reference: dict[str, set[str]]) -> dict:
    """Le dernier bloc ```chaines de la reponse contre la reference, liste par liste : les
    chaines manquantes (faux negatifs) et en trop. Exacte si aucune chaine attendue ne manque ;
    `rappel` et `precision` sur l'ensemble des listes de la reference, une liste qu'elle ne
    donne pas n'est pas notee. Sans bloc, tout est a 0."""
    blocks = FINAL_CHAINS.findall(reponse)
    if not blocks:
        return {"exactitude": 0.0, "rappel": 0.0, "precision": 0.0,
                "raison": "pas de bloc ```chaines"}  # fmt: skip
    got = decisions(blocks[-1])
    expected = proposed = hits = 0
    raisons = []
    for key in (k for k in DECISIONS if k in reference):
        want, have = reference[key], got.get(key, set())
        expected, proposed = expected + len(want), proposed + len(have)
        hits += len(want & have)
        if missing := sorted(want - have):
            raisons.append(f"{key} : manque {', '.join(missing)}")
        if extra := sorted(have - want):
            raisons.append(f"{key} : en trop {', '.join(extra)}")
    return {
        "exactitude": float(hits == expected),
        "rappel": round(hits / expected, 3) if expected else 1.0,
        "precision": round(hits / proposed, 3) if proposed else 1.0,
        "raison": " ; ".join(raisons) or "toutes les chaines attendues, aucune en trop",
    }


def execution(reponse: str, golds: list[tuple[list[str], list[tuple]]]) -> dict:
    """Les N dernieres requetes ```sql de la reponse contre les N resultats de reference (`read`,
    dont l'erreur arrete la campagne : c'est le dataset qui est faux, pas l'agent). Chaque
    reference prend la requete au resultat le plus proche (des paires les plus proches aux plus
    lointaines), une requete ne sert qu'une fois. Une question large est repondue sans toutes
    ses references : exacte si l'une est retrouvee, le juge disant si c'est celle de la question
    principale ; `lignes`, `colonnes` et `concision` en moyenne sur les references."""
    found = FINAL_SQL.findall(reponse)[-len(golds) :]
    if not found:
        return {**ZERO, "raison": "pas de requete finale"}
    gots: list[tuple[list[str], list[tuple]] | str] = []
    for sql in found:
        try:
            gots.append(read(sql))
        except (RejectedSQL, oracledb.DatabaseError) as err:
            gots.append(f"requete finale en erreur : {err}")
    scores = {(i, j): compare(gold, got) if isinstance(got, tuple) else {**ZERO, "raison": got}
              for i, gold in enumerate(golds) for j, got in enumerate(gots)}  # fmt: skip
    best: dict[int, dict] = {}
    used: set[int] = set()
    measures = ("exactitude", "lignes", "colonnes", "concision")
    for i, j in sorted(scores, key=lambda p: [scores[p][m] for m in measures], reverse=True):
        if i not in best and j not in used:
            best[i] = scores[i, j]
            used.add(j)
    paired = [best.get(i, {**ZERO, "raison": "requete absente"}) for i in range(len(golds))]
    if len(paired) == 1:
        return paired[0]
    return {
        **{m: round(mean(p[m] for p in paired), 3) for m in measures[1:]},
        "exactitude": float(any(p["exactitude"] == 1 for p in paired)),
        "raison": " | ".join(f"reference {i} : {p['raison']}" for i, p in enumerate(paired, 1)),
    }


def read(sql: str) -> tuple[list[str], list[tuple]]:
    """Colonnes et lignes d'une requete, valeurs normalisees (`_value`)."""
    sql = sql.strip().rstrip(";")
    ensure_single_select(sql)
    columns, rows = client.fetch(sql, max_rows=MAX_ROWS, max_seconds=SECONDS)
    return columns, [tuple(map(_value, row)) for row in rows]


def _value(value: object) -> object:
    """`1` et `1.0`, `'A '` et `'A'` se valent ; le reste (None, dates) tel quel."""
    if isinstance(value, int | float):
        return round(float(value), 6)
    return value.strip() if isinstance(value, str) else value


def compare(gold: tuple[list[str], list[tuple]], got: tuple[list[str], list[tuple]]) -> dict:
    """Chaque colonne de la reference prend la colonne de l'agent aux valeurs les plus proches
    (des paires les plus proches aux plus lointaines) ; les lignes, projetees sur ces colonnes,
    se comparent en multiensemble. Ni les noms, ni l'ordre des colonnes ou des lignes ne
    comptent (un ORDER BY de la reference non plus)."""
    (names, want), (got_names, rows) = gold, got
    want_cols = [Counter(r[i] for r in want) for i in range(len(names))]
    got_cols = [Counter(r[i] for r in rows) for i in range(len(got_names))]
    candidates = sorted(
        ((_overlap(w, g), i, j) for i, w in enumerate(want_cols) for j, g in enumerate(got_cols)),
        reverse=True,
    )
    pairs: dict[int, int] = {}
    for overlap, i, j in candidates:
        if overlap >= OVERLAP and i not in pairs and j not in pairs.values():
            pairs[i] = j
    kept = sorted(pairs)
    expected = Counter(tuple(r[i] for i in kept) for r in want)
    found = Counter(tuple(r[pairs[i]] for i in kept) for r in rows)
    common = (expected & found).total() if kept else 0
    lignes = 2 * common / (len(want) + len(rows)) if want or rows else 1.0  # F1 des lignes
    raison = (f"{len(want)} lignes attendues, {len(rows)} trouvees, "
              f"{len(want) - common} manquantes, {len(rows) - common} en trop")  # fmt: skip
    if missing := [n for i, n in enumerate(names) if i not in pairs]:
        raison += f" ; colonne(s) absente(s) : {', '.join(missing)}"
    if MAX_ROWS in (len(want), len(rows)):
        raison += f" ; lecture coupee a {MAX_ROWS} lignes"
    colonnes = len(pairs) / len(names) if names else 1.0
    return {
        "exactitude": float(lignes == 1 and colonnes == 1),
        "lignes": round(lignes, 3),
        "colonnes": round(colonnes, 3),
        "concision": round(min(1.0, len(names) / len(got_names)), 3),
        "raison": raison,
    }


def _overlap(a: Counter, b: Counter) -> float:
    """Part du plus petit multiensemble de valeurs retrouvee dans l'autre : une requete qui rend
    trop ou trop peu de lignes garde ses colonnes, et une colonne constante (`rang` = 1) ne
    s'apparie pas a une colonne qui contient sa valeur une fois. 1 si les deux sont vides."""
    smaller = min(a.total(), b.total())
    return (a & b).total() / smaller if smaller else float(a == b)
