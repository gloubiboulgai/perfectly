"""Glossaire des termes metier et des conventions de nommage : une seule source, lue par
`format` (fiche de table) et par le tool `glossary`. Contenu dans glossary.json, a cote.

Chaque entree est {cle: {terme, type, role}} : `type` dit ce que la cle nomme (schema, table,
column), `role` comment elle apparait dans un nom (prefix, suffix, none). Le meme decoupage en
segments sert a chercher un terme isole, une liste de termes ou un SQL entier.
"""

import json
import re
from pathlib import Path

ENTRIES: dict[str, dict[str, str]] = json.loads(
    Path(__file__).with_name("glossary.json").read_text()
)

_SEGMENT = re.compile(r"[A-Z0-9]+")


def segments(texte: str) -> list[str]:
    """Segments significatifs : 'DMDTRG.D_TIERS' -> ['DMDTRG', 'D', 'TIERS']."""
    return _SEGMENT.findall(texte.upper())


def _matches(segment: str) -> list[str]:
    """Cles du glossaire que porte `segment` : egale, ou en prefixe et en suffixe (DMDTRG)."""
    if segment in ENTRIES:
        return [segment]
    return [
        key
        for key, entry in ENTRIES.items()
        if (entry["role"] == "prefix" and segment.startswith(key))
        or (entry["role"] == "suffix" and segment.endswith(key))
    ]


def lookup(textes: list[str]) -> tuple[dict[str, dict[str, str]], list[str]]:
    """({cle: entree} dans l'ordre des rencontres, segments sans definition, dedupliques)."""
    found: dict[str, dict[str, str]] = {}
    unknown: list[str] = []
    for segment in dict.fromkeys(s for texte in textes for s in segments(texte)):
        keys = _matches(segment)
        found |= {key: ENTRIES[key] for key in keys}
        if not keys:
            unknown.append(segment)
    return found, unknown


def zone_type(schema: str) -> str:
    """Decode un schema en zone + type (ex. DMDTRG -> DMD / TRG), ou un message par defaut."""
    zone, kind = schema[:3], schema[3:]
    entries = {k: e for k, e in ENTRIES.items() if e["type"] == "schema"}
    if zone in entries and kind in entries:
        return f"{zone} ({entries[zone]['terme']}) / {kind} ({entries[kind]['terme']})"
    return "zone/type non reconnus (hors convention SDA/SDE/DMD/SIN/SIG x STG/TRG/INT)"
