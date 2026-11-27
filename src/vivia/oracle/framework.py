"""Vues du framework ETL (operations, dependances declarees, flux) : une vue par sujet dans
SQMINT, tous schemas confondus, colonnes verifiees."""

import re
from functools import cache

from vivia.lineage import strip_noise
from vivia.oracle import client

VIEW_COLUMNS = "SELECT column_name FROM all_tab_columns WHERE owner = :owner AND table_name = :name"

# Zones de donnees : un schema de donnees est une zone suivie d'un type (STG, TRG, INT).
ZONES = ("SDA", "SDE", "DMD", "SIN", "SIG")
DATA_SCHEMAS = f"^({'|'.join(ZONES)})(STG|TRG|INT)$"  # pour REGEXP_LIKE(owner, ...)

OPERATIONS = "SQMINT.V_M_OPERATION_ALL"
TRAC_DATA = "SQMINT.V_M_TRAC_DATA_ALL"
FLOW_DATA = "SQMINT.V_M_FLOW_DATA_ALL"

# Colonnes de V_M_OPERATION_ALL que lisent les outils et la couverture du lignage.
OPERATION_COLUMNS = (
    "chain_name, flow_name, operation_nr, operation_description, target_table, "
    "operation, validity_end_date"
)


@cache
def columns_of(view: str) -> tuple[str, ...]:
    """Colonnes reelles de `view` (SCHEMA.VUE), lues une fois dans ALL_TAB_COLUMNS."""
    owner, _, name = view.partition(".")
    _, rows = client.fetch(VIEW_COLUMNS, {"owner": owner, "name": name})
    if not rows:
        raise LookupError(f"vue {view} introuvable (nom ou droits ?)")
    return tuple(c for (c,) in rows)


def select(view: str, columns: str) -> str:
    """`SELECT columns FROM view`. Une colonne absente donne une erreur qui liste les colonnes
    reelles, au lieu d'un ORA-00904 sans contexte."""
    available = columns_of(view)
    missing = [c.strip() for c in columns.split(",") if c.strip().upper() not in available]
    if missing:
        raise LookupError(
            f"{view} : colonne(s) {', '.join(missing)} absente(s). "
            f"Colonnes reelles : {', '.join(available)}."
        )
    return f"SELECT {columns} FROM {view}"


def trac_name(table: str) -> str:
    """Nom d'une table tel que l'ecrit le framework (V_M_TRAC_DATA, TARGET_TABLE) : sans schema,
    ni prefixe `C0$`/`CX$` ou `V_` de vue, ni suffixe `$...`."""
    bare = strip_noise(table.rsplit(".", 1)[-1].upper())
    return re.sub(r"\$.*", "", bare.removeprefix("V_"))


def operations() -> str:
    """Toutes les operations (`OPERATIONS`), avec `OPERATION_COLUMNS`."""
    return select(OPERATIONS, OPERATION_COLUMNS)
