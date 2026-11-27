"""Requetes propres a la retro-doc. Vues du framework en (vue, colonnes) : leurs schemas sont
decouverts par `vivia.oracle.framework.union`.
"""

from vivia.oracle import framework

# Qui lit quoi : une ligne par (chaine, table cible, table source), versions en cours seulement.
TRAC = (framework.TRAC_DATA, "chain_name, target_name, source_name, validity_end_date")
TRAC_CURRENT = (
    "SELECT chain_name, target_name, source_name FROM ({source}) WHERE validity_end_date > SYSDATE"
)

# Frequence de chargement par flux.
FLOWS = ("V_M_FLOWDATA", "chain_name, flow_name, load_frequency")

OPS = (
    framework.OPERATIONS,
    "chain_name, flow_name, operation_nr, target_table, operation, validity_end_date",
)

# Toutes les operations des flux qui ecrivent dans :t, nom sans schema (tables intermediaires
# comprises).
OPERATIONS = """
    WITH ops AS (SELECT * FROM ({source}) WHERE validity_end_date > SYSDATE)
    SELECT chain_name, flow_name, operation_nr, target_table, operation FROM ops
    WHERE (chain_name, flow_name) IN (SELECT chain_name, flow_name FROM ops WHERE target_table = :t)
    ORDER BY chain_name, flow_name, operation_nr
"""

# Le framework nomme les tables sans schema : nom -> SCHEMA.TABLE (schemas TRG des zones).
TABLES = (
    "SELECT table_name, owner || '.' || table_name FROM all_tables "
    f"WHERE REGEXP_LIKE(owner, '^({'|'.join(framework.ZONES)})TRG$') ORDER BY owner"
)

PK = """
    SELECT acc.column_name
    FROM all_constraints ac JOIN all_cons_columns acc
      ON acc.owner = ac.owner AND acc.constraint_name = ac.constraint_name
    WHERE ac.owner = :owner AND ac.table_name = :name AND ac.constraint_type = 'P'
    ORDER BY acc.position
"""

TABLE_COMMENT = "SELECT comments FROM all_tab_comments WHERE owner = :owner AND table_name = :name"

COLUMNS = """
    SELECT c.column_name, c.data_type, m.comments
    FROM all_tab_columns c
    LEFT JOIN all_col_comments m
      ON m.owner = c.owner AND m.table_name = c.table_name AND m.column_name = c.column_name
    WHERE c.owner = :owner AND c.table_name = :name
    ORDER BY c.column_id
"""

EXAMPLES = "SELECT * FROM {table} FETCH FIRST 5 ROWS ONLY"
