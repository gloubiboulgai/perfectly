"""Glossaire des termes et conventions de nommage : voir `vivia.oracle.glossary` pour les
donnees et la recherche.
"""

from typing import Annotated

from pydantic import Field

from vivia.oracle import format as fmt
from vivia.oracle.glossary import lookup
from vivia.tools.errors import guarded


@guarded
def glossary(
    termes: Annotated[
        list[str],
        Field(
            description="Termes a definir. Chaque element peut etre un terme ('TIERS'), un nom "
            "de table, de flux ou de colonne ('DMDTRG.D_TIERS', 'DT_MAJ'), ou un SQL entier : "
            "il est decoupe en segments, cherches un a un."
        ),
    ],
) -> str:
    """Definitions du glossaire presentes dans `termes` : zones, types, termes metier et
    prefixes/suffixes de colonnes.

    Exemple : glossary(["SDA"]), glossary(["ID_TIERS", "DT_MAJ"]),
    glossary(["SELECT ... FROM DMDTRG.D_TIERS"])
    """
    return fmt.glossary_report(*lookup(termes))
