"""Conventions du framework ETL : schemas, noms de tables et de vues, gabarits `#NOM#` du SQL,
et ses vues (operations, dependances declarees, flux), une par sujet dans SQMINT."""

import re
from functools import cache

from sqlglot.dialects.oracle import Oracle

from vivia.oracle import client

VIEW_COLUMNS = "SELECT column_name FROM all_tab_columns WHERE owner = :owner AND table_name = :name"

# Zones de donnees : un schema de donnees est une zone suivie d'un type (STG, TRG, INT).
ZONES = ("SDA", "SDE", "DMD", "SIN", "SIG")
DATA_SCHEMAS = f"^({'|'.join(ZONES)})(STG|TRG|INT)$"  # pour REGEXP_LIKE(owner, ...)  # NOSONAR

# Dans un *INT, la vue d'interface V_X et ses variantes V_X$C, $V, $CV exposent la table X.
# Hors d'un *INT aussi, X$C, X$V, X$CV sont des variantes de X (SDATRG.T et SDATRG.T$V).
VIEW_VARIANTS = ("$C", "$V", "$CV")
VARIANT_SUFFIX = r"\$(C|V|CV)$"  # NOSONAR
VIEW_AFFIXES = rf"^V_|{VARIANT_SUFFIX}"  # regex Python et Oracle (REGEXP_REPLACE)  # NOSONAR
_WORK_PREFIX = r"^C[0X]\$"  # C0$X, CX$X : tables de travail de X  # NOSONAR

# `$` est un caractere d'identifiant Oracle valide : il apparait dans des noms reels (T$, P_X$1).
# Un blanc ou un retour a la ligne peut se glisser dans le gabarit (`#TABLE\n#`) : il est retire.
_TPL = re.compile(r"#\s*([\w$]+)\s*#")  # NOSONAR
# #SCHEMA.TABLE# : une table
_TPL_TABLE = re.compile(r"#\s*([\w$]+(?:\s*\.\s*[\w$]+)+)\s*#")  # NOSONAR
MASKED = re.compile(r"TPL#([\w$]+)#")  # un gabarit masque par `mask_templates`  # NOSONAR
# Chaines et commentaires (laisses tels quels), marqueur de jointure externe `(+)`, precision
# d'un type intervalle (`INTERVAL DAY(9) TO SECOND(9)`, que sqlglot refuse), prefixe `C0$`/`CX$`
# d'une table de travail du framework (`C0$F_T` est la table `F_T` du dictionnaire).
_NOISE = re.compile(
    r"'(?:[^']|'')*'|--[^\n]*|/\*.*?\*/|\(\s*\+\s*\)|\b(YEAR|DAY|SECOND)\s*\(\s*\d+\s*\)"  # NOSONAR
    r"|(?<![\w$])C[0X]\$(?=\w)",  # NOSONAR
    re.S | re.I,
)
# `GLOB` est un operateur SQLite pour sqlglot ; en Oracle c'est un nom comme un autre (alias).
Oracle.Tokenizer.KEYWORDS.pop("GLOB", None)

OPERATIONS = "SQMINT.V_M_OPERATION_ALL"
TRAC_DATA = "SQMINT.V_M_TRAC_DATA_ALL"
FLOW_DATA = "SQMINT.V_M_FLOW_DATA_ALL"

# Colonnes de V_M_OPERATION_ALL que lisent les outils et la couverture du lignage.
OPERATION_COLUMNS = (
    "chain_name, flow_name, operation_nr, operation_description, target_schema, target_table, "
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


def base_name(name: str) -> str:
    """Nom commun d'une table, de ses vues d'interface et de ses tables de travail, tel que
    l'ecrit le framework (V_M_TRAC_DATA, TARGET_TABLE) : SDEINT.V_P_TIERS$C, C0$P_TIERS ->
    P_TIERS. `V_` n'est retire que sans schema ou dans un *INT : SDATRG.V_X est la table V_X."""
    schema, _, bare = name.strip().upper().rpartition(".")
    if schema and not schema.endswith("INT"):
        return re.sub(_WORK_PREFIX, "", bare)  # NOSONAR
    return re.sub(f"{_WORK_PREFIX}|{VIEW_AFFIXES}", "", bare)  # NOSONAR


def mask_templates(sql: str) -> str:
    """Remplace `#NOM#` par `TPL#NOM#`, un identifiant Oracle valide, pour que sqlglot le
    traite comme un nom plutot que de bloquer sur `#` en premiere position. Un nom de table
    templatifie `#SCHEMA.TABLE#` devient simplement `SCHEMA.TABLE`. Les blancs dans le gabarit
    sont retires : `#TABLE\n#` est `#TABLE#`."""
    table = _TPL_TABLE.sub(lambda m: re.sub(r"\s", "", m[1]), sql)  # NOSONAR
    return _TPL.sub(r"TPL#\1#", table)


def strip_noise(sql: str) -> str:
    """Retire les `(+)` de jointure externe, la precision des types intervalle et les prefixes
    `C0$`/`CX$` : ils ne changent pas quelle colonne alimente laquelle, et genent sqlglot."""
    return _NOISE.sub(lambda m: m[0] if m[0][0] in "'-/" else m[1] or "", sql)


def operations() -> str:
    """Toutes les operations (`OPERATIONS`), avec `OPERATION_COLUMNS`."""
    return select(OPERATIONS, OPERATION_COLUMNS)


def current_operations(where: str, *, count_lines: bool = False) -> str:
    """Operations en vigueur avec leur SQL ou son nombre de lignes. `where` est un predicat
    fixe de l'outil, les valeurs passent par des binds."""
    detail = "REGEXP_COUNT(operation, CHR(10)) + 1" if count_lines else "operation"
    return (
        "SELECT chain_name, flow_name, operation_nr, operation_description, target_table, "
        f"{detail} FROM ({operations()}) WHERE validity_end_date > SYSDATE AND {where} "
        "ORDER BY chain_name, flow_name, operation_nr"
    )
