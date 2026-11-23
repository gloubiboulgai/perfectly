from typing import Annotated

from pydantic import Field

from vivia.oracle.glossary import lookup
from vivia.tools import tool

MAX_UNKNOWN = 10  # au-dela, l'entree est un SQL ou une longue liste : les inconnus noieraient

# --- format ---


def _report(found: dict[str, dict[str, str]], unknown: list[str]) -> str:
    if not found:
        return "Aucun terme du glossaire dans cette entree."
    roles = {"prefix": ", prefixe", "suffix": ", suffixe", "none": ""}
    lines = [f"- **{k}** ({e['type']}{roles[e['role']]}) : {e['terme']}" for k, e in found.items()]
    if unknown and len(unknown) + len(found) <= MAX_UNKNOWN:
        lines.append(f"\nSans definition : {', '.join(unknown)}.")
    return "\n".join(lines)


# --- tool ---


@tool
def lookup_glossary(
    terms: Annotated[
        list[str],
        Field(
            description="Terms to define: a word, a table, flow or column name, or a whole SQL "
            "statement, split into segments (e.g. ['DMDTRG.D_TIERS', 'DT_MAJ'])."
        ),
    ],
) -> str:
    """Define the business terms and naming conventions found in `terms`.

    Covers zones, table types, business terms and column prefixes or suffixes.

    Example: lookup_glossary(["ID_TIERS", "DT_MAJ"])
    """
    return _report(*lookup(terms))
