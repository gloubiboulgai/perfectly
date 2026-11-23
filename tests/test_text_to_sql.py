"""Outils text-to-sql (hors MCP) : verified queries sans base, compile_sql et compare_sql
contre `docker/oracle-test`.
"""

import unittest

from tests.oracle_env import require_oracle
from vivia.tools.text_to_sql.compare_sql import compare_sql
from vivia.tools.text_to_sql.compile_sql import compile_sql
from vivia.tools.text_to_sql.find_verified_query import find_verified_query


class FindVerifiedQueryTests(unittest.TestCase):
    def test_matches_by_keyword(self) -> None:
        result = find_verified_query("tiers crees avant")
        self.assertIn("```sql", result)
        self.assertIn("SDATRG.TIERS", result)

    def test_no_match(self) -> None:
        result = find_verified_query("xyzzy inexistant")
        self.assertIn("Aucune requete", result)


class TextToSqlOracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        require_oracle()

    def test_compile_sql_accepts_a_valid_select(self) -> None:
        result = compile_sql("SELECT id_tiers, nom FROM DMDTRG.D_TIERS")
        self.assertIn("OK", result)
        self.assertIn("ID_TIERS", result)

    def test_compile_sql_reports_the_ora_error_and_location(self) -> None:
        result = compile_sql("SELECT nope_column FROM DMDTRG.D_TIERS")
        self.assertIn("ORA-00904", result)

    def test_compile_sql_substitutes_quoted_templates(self) -> None:
        result = compile_sql(
            "SELECT * FROM SDATRG.TIERS WHERE date_creation <= TO_DATE('#PNDATE#','YYYYMMDD')"
        )
        self.assertIn("OK", result)

    def test_compile_sql_rejects_dml(self) -> None:
        result = compile_sql("DELETE FROM SDATRG.TIERS")
        self.assertIn("Rejete", result)

    def test_compare_sql_reports_identical_when_logic_is_unchanged(self) -> None:
        # Operation 1 du flux P_TIERS (SDEINT.V_M_OPERATION, init.sql) : meme resultat.
        result = compare_sql(
            "P_TIERS",
            1,
            "SELECT ID_TIERS, NOM, PRENOM, SEGMENT, PAYS, "
            "TO_DATE('#PNDATE#','YYYYMMDD') DT_DEB, DATE '9999-12-31' DT_FIN FROM SDAINT.V_TIERS",
        )
        self.assertIn("IDENTIQUE", result)

    def test_compare_sql_reports_different_when_logic_changes(self) -> None:
        result = compare_sql(
            "P_TIERS", 1, "SELECT ID_TIERS FROM SDAINT.V_TIERS WHERE SEGMENT = 'PRO'"
        )
        self.assertIn("DIFFERENT", result)

    def test_compare_sql_reports_the_ora_error_on_the_new_sql(self) -> None:
        result = compare_sql("P_TIERS", 1, "SELECT nope_column FROM SDAINT.V_TIERS")
        self.assertIn("ORA-00904", result)

    def test_compare_sql_rejects_dml(self) -> None:
        result = compare_sql("P_TIERS", 1, "DELETE FROM SDATRG.TIERS")
        self.assertIn("Rejete", result)

    def test_compare_sql_unknown_operation_gives_an_actionable_error(self) -> None:
        result = compare_sql("NOPE_FLUX_XYZ", 999, "SELECT 1 FROM DUAL")
        self.assertIn("introuvable", result)

    def test_compare_sql_reports_a_timeout_distinctly_from_a_compile_error(self) -> None:
        # Produit volontairement trop de lignes pour un budget d'1s, quelle que soit la machine.
        slow = (
            "SELECT a.c FROM "
            "(SELECT LEVEL c FROM DUAL CONNECT BY LEVEL <= 6000) a, "
            "(SELECT LEVEL c FROM DUAL CONNECT BY LEVEL <= 6000) b"
        )
        result = compare_sql("P_TIERS", 1, slow, max_seconds=1)
        self.assertIn("Depassement", result)
