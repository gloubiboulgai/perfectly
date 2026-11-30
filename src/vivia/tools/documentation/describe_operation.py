from typing import Annotated

from pydantic import Field

from vivia import documentation
from vivia.documentation import Operation, text
from vivia.oracle.format import truncate
from vivia.tools import tool

SHOWN = {"operation_nr", "target"}  # deja dans le titre
SUMMARY_CHARS = 150  # resume d'une operation dans la vue d'un flux

# --- format ---


def _detail(op: Operation) -> str:
    """Tous les champs de l'operation, ceux qu'on ne connait pas compris : une liste en puces."""
    lines = [f"## {op.title()}", f"Flux {op.flow} : {op.flow_purpose}"]
    for key, value in op.doc.items():
        if key in SHOWN:
            continue
        if isinstance(value, list):
            lines += [f"{key} :", *(f"- {text(v)}" for v in value)]
        else:
            lines.append(f"{key} : {text(value)}")
    return "\n".join(lines)


def _short(summary: str) -> str:
    """Le resume coupe sur un mot : un long flux doit tenir en entier dans la page."""
    summary = " ".join(summary.split())
    if len(summary) <= SUMMARY_CHARS:
        return summary
    return summary[:SUMMARY_CHARS].rsplit(" ", 1)[0] + " …"


def _flow(ops: list[Operation]) -> str:
    """Le flux en une page : son but, puis une ligne par operation."""
    lines = [f"## Flux {ops[0].chain}.{ops[0].flow}", ops[0].flow_purpose, ""]
    for op in ops:
        lines += [f"- {op.title()}", f"  - {_short(text(op.doc.get('summary')))}"]
    lines.append("\nDetail : describe_operation avec `operation_nr` ; SQL : get_operation.")
    return truncate("\n".join(lines))


# --- tool ---


@tool
def describe_operation(
    flow: Annotated[str, Field(description="ELT flow name (e.g. 'P_TIERS').")],
    operation_nr: Annotated[
        int | None,
        Field(description="Operation number within the flow. Omitted: an overview of the flow."),
    ] = None,
    chain: Annotated[
        str | None,
        Field(
            description="Chain of the flow, when its name exists in several chains "
            "(e.g. 'SDE_LOAD')."
        ),
    ] = None,
) -> str:
    """Describe what a documented ETL operation does: summary, sources, key transformations.

    Without `operation_nr`, gives the purpose of the flow and one line per operation. The SQL
    is read with get_operation, which takes the same arguments.

    Example: describe_operation("P_TIERS", operation_nr=3, chain="SDE_LOAD")
    """
    flow, chain = flow.strip().upper(), (chain or "").strip().upper()
    ops = [
        op
        for op in documentation.operations()
        if op.flow == flow
        and (not chain or op.chain == chain)
        and (operation_nr is None or op.operation_nr == operation_nr)
    ]
    if not ops:
        raise LookupError(
            f"Flux {flow}{f' op {operation_nr}' if operation_nr is not None else ''} non "
            "documente : chercher avec find_operations, ou lire le SQL avec get_operation."
        )
    if len(chains := sorted({op.chain for op in ops})) > 1:
        raise LookupError(
            f"Flux {flow} dans plusieurs chaines ({', '.join(chains)}) : preciser `chain`."
        )
    if operation_nr is None:
        return _flow(ops)
    return truncate("\n\n".join(map(_detail, ops)))
