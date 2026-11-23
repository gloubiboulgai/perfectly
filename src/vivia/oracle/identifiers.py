"""Normalisation des noms Oracle : SCHEMA.TABLE ou nom seul, ambiguite levee par requete."""

import re
from typing import NamedTuple

from vivia.oracle.client import fetch
from vivia.oracle.queries import RESOLVE_OWNERS

_QUALIFIED = re.compile(r"^([A-Za-z0-9_$#]+)\.([A-Za-z0-9_$#]+)$")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]*$")


class ObjectName(NamedTuple):
    schema: str
    name: str

    def __str__(self) -> str:
        return f"{self.schema}.{self.name}"


def parse(name: str) -> tuple[str | None, str]:
    """Normalise en majuscules ; separe SCHEMA.TABLE sans toucher la base."""
    normalized = name.strip().upper()
    match = _QUALIFIED.match(normalized)
    return (match[1], match[2]) if match else (None, normalized)


def resolve(name: str) -> ObjectName:
    """Comme `parse`, mais resout un nom seul par requete sur ALL_OBJECTS si besoin."""
    schema, obj = parse(name)
    if schema:
        return ObjectName(schema, obj)
    _, rows = fetch(RESOLVE_OWNERS, {"name": obj})
    owners = sorted(r[0] for r in rows)
    if not owners:
        raise LookupError(f"objet inconnu : {obj}. Utiliser search_objects pour le retrouver.")
    if len(owners) > 1:
        raise LookupError(
            f"« {obj} » existe dans plusieurs schemas ({', '.join(owners)}). Preciser SCHEMA.{obj}."
        )
    return ObjectName(owners[0], obj)


def ensure_identifier(name: str) -> str:
    """Valide un identifiant Oracle nu (colonne), sans requete : refuse tout fragment SQL."""
    normalized = name.strip().upper()
    if not _IDENT.match(normalized):
        raise ValueError(f"nom de colonne invalide : {name}")
    return normalized
