"""Vues du framework ETL : schemas decouverts dans le dictionnaire, colonnes verifiees."""

import re
from functools import cache

from vivia.lineage import strip_noise
from vivia.oracle import client

VIEW_OWNERS = "SELECT owner FROM all_views WHERE view_name = :name ORDER BY owner"
VIEW_COLUMNS = "SELECT owner, column_name FROM all_tab_columns WHERE table_name = :name"

# Zones de donnees : un schema de donnees est une zone suivie d'un type (STG, TRG, INT).
ZONES = ("SDA", "SDE", "DMD", "SIN", "SIG")
DATA_SCHEMAS = f"^({'|'.join(ZONES)})(STG|TRG|INT)$"  # pour REGEXP_LIKE(owner, ...)

# Toutes les operations et toutes les dependances declarees, tous schemas confondus.
OPERATIONS = "SQMINT.V_M_OPERATION_ALL"
TRAC_DATA = "SQMINT.V_M_TRAC_DATA_ALL"

# Colonnes de V_M_OPERATION que lisent les outils et la couverture du lignage.
OPERATION_COLUMNS = (
    "chain_name, flow_name, operation_nr, operation_description, target_table, "
    "operation, validity_end_date"
)

# Schemas lus pour une vue du framework nommee sans schema (V_M_FLOWDATA). Les autres schemas
# qui exposent la meme vue sont ignores.
SCHEMAS = ("SDEINT", "DMDINT")


@cache
def schemas(view: str) -> tuple[str, ...]:
    """Schemas qui exposent `view`, verifies une fois dans ALL_VIEWS : le sien si `view` est
    qualifiee (`SQMINT.V_M_OPERATION_ALL`), sinon ceux de `SCHEMAS`."""
    owner, _, name = view.rpartition(".")
    allowed = (owner,) if owner else SCHEMAS
    _, rows = client.fetch(VIEW_OWNERS, {"name": name})
    owners = tuple(o for (o,) in rows if o in allowed)
    if not owners:
        raise LookupError(f"vue {name} introuvable dans {', '.join(allowed)} (nom ou droits ?)")
    return owners


@cache
def columns_of(view: str) -> dict[str, tuple[str, ...]]:
    """{schema: colonnes reelles} de `view`, lues une fois dans ALL_TAB_COLUMNS."""
    _, rows = client.fetch(VIEW_COLUMNS, {"name": view.rpartition(".")[2]})
    return {s: tuple(c for o, c in rows if o == s) for s in schemas(view)}


def union(view: str, columns: str) -> str:
    """`view` de tous les schemas qui l'exposent (`schemas`), comme une seule source SQL.

    Une colonne absente d'un schema donne une erreur qui liste les colonnes reelles, au lieu
    d'un ORA-00904 sans contexte.
    """
    name = view.rpartition(".")[2]
    wanted = [c.strip() for c in columns.split(",")]
    for schema, available in columns_of(view).items():
        missing = [c for c in wanted if c.upper() not in available]
        if missing:
            raise LookupError(
                f"{schema}.{name} : colonne(s) {', '.join(missing)} absente(s). "
                f"Colonnes reelles : {', '.join(available)}."
            )
    return " UNION ALL ".join(f"SELECT {columns} FROM {s}.{name}" for s in schemas(view))


def trac_name(table: str) -> str:
    """Nom d'une table tel que l'ecrit le framework (V_M_TRAC_DATA, TARGET_TABLE) : sans schema,
    ni prefixe `C0$`/`CX$` ou `V_` de vue, ni suffixe `$...`."""
    bare = strip_noise(table.rsplit(".", 1)[-1].upper())
    return re.sub(r"\$.*", "", bare.removeprefix("V_"))


def operations() -> str:
    """Toutes les operations (`OPERATIONS`), avec `OPERATION_COLUMNS`."""
    return union(OPERATIONS, OPERATION_COLUMNS)
