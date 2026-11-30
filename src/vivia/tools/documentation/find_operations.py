from typing import Annotated

from pydantic import Field

from vivia import documentation
from vivia.documentation import Operation
from vivia.oracle.format import truncate
from vivia.tools import tool

LIMIT = 10

# --- format ---


def _card(o: Operation) -> str:
    lines = [
        f"### {o.flow} op {o.operation_nr} (chaine {o.chain}) -> `{o.target}`",
        o.description,
        f"Resume : {o.summary}",
        f"Sources : {', '.join(f'`{s}`' for s in o.sources) or 'aucune'}",
    ]
    if o.transformations:
        lines += ["Transformations :", *(f"- {t}" for t in o.transformations)]
    return "\n".join(lines)


def _report(found: list[tuple[Operation, float]]) -> str:
    footer = f"{LIMIT} operations au plus. SQL : get_operation(flow, operation_nr, chain)."
    return truncate("\n\n".join([*(_card(o) for o, _ in found), footer]))


# --- tool ---


@tool
def find_operations(
    terms: Annotated[
        list[str],
        Field(
            description="Business words or phrases; every word of a phrase must appear. Give 2 "
            "to 4 wordings or synonyms (e.g. ['score risque', 'notation client'])."
        ),
    ],
) -> str:
    """Find documented ETL operations by business topic, best matches first (10 at most).

    Accents and case are ignored; an operation matching any term is returned, with its target,
    sources, summary and key transformations. get_operation shows its SQL.

    Example: find_operations(["score risque", "notation client"])
    """
    found = documentation.search(terms, LIMIT)
    if not found:
        raise LookupError(
            "Aucune operation documentee ne contient ces termes : essayer d'autres formulations "
            "ou synonymes, ou search_operations pour chercher dans le SQL."
        )
    return _report(found)
