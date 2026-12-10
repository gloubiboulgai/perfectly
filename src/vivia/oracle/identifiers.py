"""Normalisation des noms Oracle : SCHEMA.TABLE ou nom seul, ambiguite levee par requete."""

import re
from typing import NamedTuple

from vivia.oracle.client import fetch
from vivia.oracle.framework import DATA_SCHEMAS, VIEW_AFFIXES, base_name

# Tables et vues des schemas de donnees avec leur nom commun (`base`, comme `base_name`).
DATA_OBJECTS = f"""
    SELECT owner, object_name, CASE WHEN owner LIKE '%INT'
        THEN REGEXP_REPLACE(object_name, '{VIEW_AFFIXES}') ELSE object_name END AS base
    FROM all_objects
    WHERE object_type IN ('TABLE', 'VIEW') AND REGEXP_LIKE(owner, '{DATA_SCHEMAS}')
"""

# L'objet demande (tout schema), et ceux de meme nom commun pour l'erreur s'il est introuvable
# (`:name` aussi : une table V_X hors *INT a pour nom commun V_X).
RESOLVE = f"""
    SELECT owner, object_name FROM ({DATA_OBJECTS}) WHERE base IN (:base, :name)
    UNION
    SELECT owner, object_name FROM all_objects
    WHERE object_name = :name AND object_type IN ('TABLE', 'VIEW')
"""

_QUALIFIED = re.compile(r"^([A-Za-z0-9_$#]+)\.([A-Za-z0-9_$#]+)$")  # NOSONAR
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]*$")  # NOSONAR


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
    """Comme `parse`, en verifiant l'objet ; un nom seul est cherche dans tous les schemas.
    Introuvable : l'erreur cite la table et les vues de meme nom commun."""
    schema, obj = parse(name)
    _, rows = fetch(RESOLVE, {"base": base_name(obj), "name": obj})
    owners = sorted(owner for owner, found in rows if found == obj and schema in (None, owner))
    if len(owners) == 1:
        return ObjectName(owners[0], obj)
    if owners:
        raise LookupError(
            f"« {obj} » existe dans plusieurs schemas ({', '.join(owners)}). Preciser SCHEMA.{obj}."
        )
    wanted = f"{schema}.{obj}" if schema else obj
    same = sorted(f"{owner}.{found}" for owner, found in rows)
    if not same:
        raise LookupError(f"objet inconnu : {wanted}. Utiliser search_objects pour le retrouver.")
    raise LookupError(f"{wanted} introuvable. Meme table ou vue d'interface : {', '.join(same)}.")


def ensure_identifier(name: str) -> str:
    """Valide un identifiant Oracle nu (colonne), sans requete : refuse tout fragment SQL."""
    normalized = name.strip().upper()
    if not _IDENT.match(normalized):
        raise ValueError(f"nom de colonne invalide : {name}")
    return normalized
