"""Normalisation des noms Oracle : SCHEMA.TABLE ou nom seul, ambiguite levee par requete."""

import re
from typing import NamedTuple

from vivia.oracle.client import fetch
from vivia.oracle.queries import RESOLVE

_QUALIFIED = re.compile(r"^([A-Za-z0-9_$#]+)\.([A-Za-z0-9_$#]+)$")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]*$")
_VIEW_AFFIXES = re.compile(r"^V_|\$(C|V|CV)$")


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


def base_name(name: str) -> str:
    """Nom commun d'une table et de ses vues d'interface : SDEINT.V_P_TIERS$C -> P_TIERS."""
    return _VIEW_AFFIXES.sub("", name.strip().upper().rpartition(".")[2])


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
