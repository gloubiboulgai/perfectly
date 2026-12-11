from typing import Annotated

from pydantic import Field

from vivia import documentation
from vivia.documentation import Operation, pairs, text
from vivia.oracle.format import truncate
from vivia.tools import tool

SHOWN = {"operation_nr", "description", "target_table"}  # deja dans le titre
FLOW_SHOWN = {"flow_name", "operation_count"}  # le nom est dans le titre ; le compte, la liste

# --- format ---


def _fields(doc: dict, shown: set[str]) -> list[str]:
    """Tous les champs, ceux qu'on ne connait pas compris : une liste ou un objet en puces."""
    lines = []
    for key, value in doc.items():
        if key in shown:
            continue
        if isinstance(value, list | dict):
            items = pairs(value) if isinstance(value, dict) else map(text, value)
            lines += [f"{key} :", *(f"- {item}" for item in items)]
        else:
            lines.append(f"{key} : {text(value)}")
    return lines


def _detail(op: Operation) -> str:
    """L'operation, champ par champ, sous le but de son flux."""
    purpose = text(op.flow_doc.get("purpose"))
    return "\n".join([f"## {op.title()}", f"Flux {op.flow} : {purpose}", *_fields(op.doc, SHOWN)])


def _flow(ops: list[Operation]) -> str:
    """Le flux en une page : ses champs (but, sequence, lignage...), puis une ligne par
    operation."""
    lines = [f"## Flux {ops[0].chain}.{ops[0].flow}", *_fields(ops[0].flow_doc, FLOW_SHOWN), ""]
    for op in ops:
        lines += [f"- {op.title()}", f"  - {text(op.doc.get('transformation_summary'))}"]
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

    Without `operation_nr`, gives the flow's purpose, sequence and lineage, and one line per
    operation. The SQL is read with get_operation, which takes the same arguments.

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
