from collections import defaultdict
from typing import Annotated

from pydantic import Field

from vivia import documentation
from vivia.documentation import Hit
from vivia.tools import tool

OPERATIONS = 100  # operations lues pour classer les tables
LIMIT = 20

# --- format ---


def _report(terms: list[str], hits: list[Hit]) -> str:
    # Score par table : d'abord comme cible (la table qui porte le sujet), puis comme source.
    scores: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    best: dict[str, Hit] = {}  # operation la plus pertinente qui ecrit la table
    for hit in hits:
        op = hit.operation
        for table, role in [(op.target, 0), *((s, 1) for s in op.sources)]:
            scores[table][role] += hit.score
            counts[table][role] += 1
            if role == 0:
                best.setdefault(table, hit)
    tables = sorted(scores, key=lambda t: tuple(scores[t]), reverse=True)[:LIMIT]
    lines = [f"{len(tables)} table(s) pour {', '.join(f'« {t} »' for t in terms)} :", ""]
    for table in tables:
        written, read = counts[table]
        roles = [f"cible de {written} operation(s)"] * bool(written)
        roles += [f"source de {read}"] * bool(read)
        line = f"- `{table}` : {', '.join(roles)}"
        if hit := best.get(table):
            op = hit.operation
            line += f" — {op.chain}.{op.flow} op {op.operation_nr} : {hit.extract}"
        lines.append(line)
    lines.append(
        f"\n{LIMIT} tables au plus. Structure : describe_table ; operations : find_operations."
    )
    return "\n".join(lines)


# --- tool ---


@tool
def find_tables(
    terms: Annotated[
        list[str],
        Field(
            description="Business words or phrases; every word of a phrase must appear. Give 2 "
            "to 4 wordings or synonyms (e.g. ['score risque', 'notation client'])."
        ),
    ],
) -> str:
    """Find the tables a business topic is about, from the documented ETL operations (20 at most).

    Tables written by matching operations come first, then the tables they read. Unlike
    search_objects, which matches names only, it searches summaries and transformations.

    Example: find_tables(["score risque", "notation client"])
    """
    hits = documentation.search(terms, OPERATIONS)
    if not hits:
        raise LookupError(
            "Aucune operation documentee ne contient ces termes : essayer d'autres formulations "
            "ou synonymes, ou search_objects pour chercher par nom de table."
        )
    return _report(terms, hits)
