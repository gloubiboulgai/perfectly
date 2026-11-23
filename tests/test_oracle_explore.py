"""Integration : les outils d'exploration contre `docker/oracle-test` (schemas zone+type)."""

import unittest

from tests.oracle_env import require_oracle
from vivia.tools.explore.check_grain import check_grain
from vivia.tools.explore.describe_table import describe_table
from vivia.tools.explore.get_operation import get_operation
from vivia.tools.explore.list_operations import list_operations
from vivia.tools.explore.run_select import run_select
from vivia.tools.explore.search_objects import search_objects
from vivia.tools.explore.search_operations import search_operations


class OracleExploreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        require_oracle()

    def test_describe_table_reports_columns_and_zone(self) -> None:
        result = describe_table("DMDTRG.D_TIERS")
        self.assertIn("ID_TIERS", result)
        self.assertIn("DMD", result)

    def test_describe_table_shows_the_view_definition(self) -> None:
        result = describe_table("SDAINT.V_TIERS")
        self.assertIn("SELECT", result.upper())

    def test_describe_table_unknown_object_gives_actionable_error(self) -> None:
        result = describe_table("NOPE_TABLE_XYZ")
        self.assertIn("search_objects", result)

    def test_describe_table_reports_ambiguous_bare_name(self) -> None:
        # M_OPERATION existe dans SDATRG, SDETRG et DMDTRG (init.sql).
        result = describe_table("M_OPERATION")
        self.assertIn("plusieurs schemas", result)

    def test_search_objects_finds_by_name(self) -> None:
        result = search_objects("tiers")
        self.assertIn("TIERS", result)

    def test_search_objects_filters_by_zone(self) -> None:
        result = search_objects("tiers", zone="DMD")
        self.assertIn("DMDTRG", result)
        self.assertNotIn("SDATRG", result)

    def test_run_select_caps_rows(self) -> None:
        result = run_select("SELECT * FROM SDATRG.MOUVEMENT", max_rows=3)
        data_lines = [line for line in result.splitlines() if line.startswith("| ")]
        self.assertEqual(len(data_lines) - 2, 3)  # moins l'entete et le separateur

    def test_run_select_rejects_dml(self) -> None:
        result = run_select("DELETE FROM SDATRG.MOUVEMENT")
        self.assertIn("Rejete", result)

    def test_check_grain_detects_duplicates(self) -> None:
        # DEVISE vaut 'EUR' pour les 20 lignes du jeu de test.
        result = check_grain("SDATRG.MOUVEMENT", ["devise"])
        self.assertIn("doublons", result.lower())

    def test_check_grain_on_a_true_key_has_no_duplicates(self) -> None:
        result = check_grain("SDATRG.MOUVEMENT", ["id_mouvement"])
        self.assertNotIn("doublons", result.lower())

    def test_check_grain_rejects_an_unsafe_filter(self) -> None:
        result = check_grain("SDATRG.MOUVEMENT", ["id_mouvement"], filtre="1=1; DROP TABLE x")
        self.assertIn("Erreur", result)

    def test_describe_table_profiles_each_column_on_a_sample(self) -> None:
        result = describe_table("SDETRG.P_TIERS")
        self.assertIn("Lignes :", result)
        self.assertNotIn("blocs", result)
        self.assertRegex(result, r"- `SEGMENT` VARCHAR2 \w+ \| .*null")
        # Une vue : le profil porte sur sa table (SAMPLE refuse, ou accepte, selon la vue).
        self.assertIn("Lignes :", describe_table("SDEINT.V_P_TIERS"))

    def test_expired_operation_versions_and_sda_operations_are_not_read(self) -> None:
        # init.sql : P_TIERS a une version perimee (fin de validite en 2020) ; SDA sans framework.
        self.assertNotIn("Version perimee", get_operation("P_TIERS"))
        self.assertIn("Aucune operation", list_operations("SDA_LOAD"))

    def test_get_operation_reads_the_int_view(self) -> None:
        result = get_operation("P_TIERS")
        self.assertIn("SDE_LOAD.P_TIERS op 1 -> `P_TIERS`", result)
        self.assertIn("FROM SDAINT.V_TIERS", result)

    def test_search_operations_finds_a_table_read_in_the_sql(self) -> None:
        result = search_operations("SDAINT.V_MOUVEMENT")
        self.assertIn("P_FLUX", result)

    def test_list_operations_of_a_chain(self) -> None:
        result = list_operations("SDE_LOAD")
        self.assertIn("| SDE_LOAD | P_FLUX | 2 |", result)


if __name__ == "__main__":
    unittest.main()
