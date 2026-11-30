from typing import Annotated

from pydantic import Field

from vivia import documentation
from vivia.documentation import Hit
from vivia.oracle.format import operation_title, truncate
from vivia.tools import tool

LIMIT = 15

# --- format ---


def _report(terms: list[str], hits: list[Hit]) -> str:
    lines = [f"## Operations sur {', '.join(f'« {t} »' for t in terms)}"]
    for op, _, extract in hits:  # sans la description : l'extrait suffit a juger, et est court
        title = operation_title(op.chain, op.flow, op.operation_nr, None, op.target)
        lines += [f"- {title}", f"  - {extract}"]
    lines.append(
        f"\n{LIMIT} operations au plus. Ce qu'elle fait : describe_operation(flow, operation_nr, "
        "chain) ; son SQL : get_operation(flow, operation_nr, chain)."
    )
    return truncate("\n".join(lines))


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
    """Find documented ETL operations by business topic, best matches first (15 at most).

    Searches the summaries, transformations, targets and sources, accents and case ignored; an
    operation matching any term is returned with the passage that matched. describe_operation
    tells what it does, get_operation shows its SQL.

    Example: find_operations(["score risque", "notation client"])
    """
    hits = documentation.search(terms, LIMIT)
    if not hits:
        raise LookupError(
            "Aucune operation documentee ne contient ces termes : essayer d'autres formulations "
            "ou synonymes, ou search_sql pour chercher un fragment de code dans le SQL."
        )
    return _report(terms, hits)
