"""SQL des outils text-to-sql. Memes conventions que `vivia.tools.explore.queries`."""

COMPILE_SQL_PROBE = "SELECT * FROM (\n{sql}\n) WHERE 1 = 0 FETCH FIRST 0 ROWS ONLY"

COMPARE_SQL_PROBE = "SELECT COUNT(*) n, SUM(ORA_HASH(JSON_OBJECT(*))) checksum FROM (\n{sql}\n)"

# SQL d'une operation du framework ELT ({source} : `framework.union`), version en cours de
# validite. OPERATION_NR n'est unique que dans un flux : la chaine peut lever l'ambiguite.
OPERATION_SQL = (
    "SELECT chain_name, operation FROM ({source}) "
    "WHERE validity_end_date > SYSDATE AND flow_name = :flux AND operation_nr = :nr {chaine}"
)
