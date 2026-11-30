from collections import defaultdict
from typing import Annotated

from pydantic import Field

from vivia import documentation
from vivia.documentation import Operation
from vivia.tools import tool

OPERATIONS = 100  # operations lues pour classer les tables
LIMIT = 20

# --- format ---


def _report(found: list[tuple[Operation, float]]) -> str:
    # Score par table : d'abord comme cible (la table qui porte le sujet), puis comme source.
    scores: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    best: dict[str, Operation] = {}  # operation la plus pertinente qui ecrit la table
    for op, score in found:
        for table, role in [(op.target, 0), *((s, 1) for s in op.sources)]:
            scores[table][role] += score
            counts[table][role] += 1
            if role == 0:
                best.setdefault(table, op)
    lines = []
    for table in sorted(scores, key=lambda t: tuple(scores[t]), reverse=True)[:LIMIT]:
        written, read = counts[table]
        roles = [f"cible de {written} operation(s)"] * bool(written)
        roles += [f"source de {read}"] * bool(read)
        op = best.get(table)
        example = f" — {op.flow} op {op.operation_nr} : {op.summary}" if op else ""
        lines.append(f"- `{table}` : {', '.join(roles)}{example}")
    footer = f"\n\n{LIMIT} tables au plus. Structure : describe_table ; detail : find_operations."
    return "\n".join(lines) + footer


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
    found = documentation.search(terms, OPERATIONS)
    if not found:
        raise LookupError(
            "Aucune operation documentee ne contient ces termes : essayer d'autres formulations "
            "ou synonymes, ou search_objects pour chercher par nom de table."
        )
    return _report(found)
