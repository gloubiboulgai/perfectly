"""Integration : les outils d'exploration contre `docker/oracle-test` (schemas zone+type)."""

import unittest

from tests.oracle_env import require_oracle
from vivia.tools.explore.check_grain import check_grain
from vivia.tools.explore.describe_table import describe_table
from vivia.tools.explore.get_operation import get_operation
from vivia.tools.explore.list_operations import list_operations
from vivia.tools.explore.run_select import BUDGET, run_select
from vivia.tools.explore.run_select import _report as select_report
from vivia.tools.explore.search_objects import LIMIT, _report, search_objects
from vivia.tools.explore.search_sql import search_sql


class SelectReportTests(unittest.TestCase):
    def test_fewer_columns_read_more_rows(self) -> None:
        narrow = select_report(["ID"], [(i,) for i in range(500)])
        wide = select_report(["ID", "SQL"], [(i, "x" * 300) for i in range(500)])
        self.assertTrue(narrow.startswith("500 ligne(s) :"))
        read = int(wide.split(" les ")[1].split()[0])
        self.assertLess(read * 200, BUDGET)  # cellules coupees a 200 : quelques centaines au plus
        self.assertIn(f"| {read - 1} | ", wide)
        self.assertNotIn(f"| {read} | ", wide)
        self.assertTrue(wide.endswith(f"OFFSET {read} ROWS FETCH NEXT n ROWS ONLY."))

    def test_a_row_wider_than_the_budget_is_still_read(self) -> None:
        row = tuple("x" * 200 for _ in range(200))
        report = select_report([f"C{i}" for i in range(200)], [row, row])
        self.assertTrue(report.startswith("2 ligne(s), les 1 premiere(s)"))


class SearchReportTests(unittest.TestCase):
    def test_a_table_and_its_interface_views_share_one_line(self) -> None:
        rows = [
            ("DMDTRG", "D_TIERS", "D_TIERS"),
            ("SDEINT", "V_P_TIERS$C", "P_TIERS"),
            ("SDEINT", "V_P_TIERS", "P_TIERS"),
            ("SDEINT", "V_P_TIERS$CV", "P_TIERS"),
            ("SDETRG", "P_TIERS", "P_TIERS"),
            ("SDESTG", "P_TIERS", "P_TIERS"),
            ("SDEINT", "V_X$V", "X"),
        ]
        self.assertEqual(
            _report("tiers", None, rows).splitlines()[2:],
            [
                "- DMDTRG.D_TIERS",
                # Deux schemas portent la table ; la vue sans suffixe est la, donc nommee.
                "- SDESTG.P_TIERS, SDETRG.P_TIERS — vues : SDEINT.V_P_TIERS, V_P_TIERS$C, "
                "V_P_TIERS$CV",
                "- SDEINT.V_X$V",  # aucune table : la vue est seule sur sa ligne
            ],
        )

    def test_a_view_without_its_unsuffixed_variant_keeps_every_whole_name(self) -> None:
        rows = [("SDETRG", "P_TIERS", "P_TIERS"), ("SDEINT", "V_P_TIERS$CV", "P_TIERS")]
        line = _report("p_tiers", None, rows).splitlines()[2]
        self.assertEqual(line, "- SDETRG.P_TIERS — vues : SDEINT.V_P_TIERS$CV")

    def test_a_long_result_is_capped(self) -> None:
        # 300 noms longs depassent les 8000 caracteres de `truncate` : la fin est coupee.
        rows = [("DMDTRG", f"D_COMPTE_TITRES_{i:03d}", f"D_COMPTE_TITRES_{i:03d}")
                for i in range(LIMIT)]  # fmt: skip
        report = _report("compte", None, rows)
        self.assertLessEqual(len(report), 8100)
        self.assertIn("tronque a 8000 caracteres", report)

    def test_no_result_says_what_to_try(self) -> None:
        self.assertEqual(
            _report("tiesr", "SDE", []),
            "Aucun resultat pour « tiesr » en zone SDE. Essayer un fragment plus court.",
        )


class OracleExploreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        require_oracle()

    def test_describe_table_reports_columns(self) -> None:
        result = describe_table("DMDTRG.D_TIERS")
        self.assertIn("ID_TIERS", result)
        self.assertNotIn("Zone/type", result)  # le modele decode le schema seul

    def test_describe_table_of_a_view_does_not_repeat_its_sql(self) -> None:
        self.assertNotIn("SELECT", describe_table("SDAINT.V_TIERS"))

    def test_describe_table_unknown_object_gives_actionable_error(self) -> None:
        result = describe_table("NOPE_TABLE_XYZ")
        self.assertIn("search_objects", result)

    def test_describe_table_reports_ambiguous_bare_name(self) -> None:
        # M_OPERATION existe dans SDATRG, SDETRG et DMDTRG (init.sql).
        result = describe_table("M_OPERATION")
        self.assertIn("plusieurs schemas", result)

    def test_search_objects_finds_a_table_by_its_view_name_and_back(self) -> None:
        expected = "- SDETRG.P_TIERS — vues : SDEINT.V_P_TIERS"
        for text in ("tiers", "V_P_TIERS$C", "SDEINT.V_P_TIERS", "SDETRG.P_TIERS"):
            self.assertIn(expected, search_objects(text))

    def test_search_objects_ignores_system_schemas(self) -> None:
        self.assertIn("Aucun resultat", search_objects("TAB_COLUMNS"))

    def test_describe_table_with_the_wrong_schema_names_the_table_and_its_view(self) -> None:
        result = describe_table("SDEINT.P_TIERS")
        self.assertIn("SDEINT.V_P_TIERS, SDETRG.P_TIERS", result)

    def test_search_objects_filters_by_zone(self) -> None:
        result = search_objects("tiers", zone="DMD")
        self.assertIn("DMDTRG", result)
        self.assertNotIn("SDATRG", result)

    def test_run_select_counts_the_rows_and_reads_those_in_the_budget(self) -> None:
        result = run_select("SELECT ID_MOUVEMENT FROM SDATRG.MOUVEMENT WHERE ROWNUM <= 30")
        self.assertTrue(result.startswith("30 ligne(s) :"))
        data_lines = [line for line in result.splitlines() if line.startswith("| ")]
        self.assertEqual(len(data_lines) - 2, 30)  # moins l'entete et le separateur

    def test_run_select_says_when_the_read_is_cut_and_how_to_page(self) -> None:
        result = run_select("SELECT * FROM SDATRG.MOUVEMENT")
        self.assertIn("lecture coupee a 1000", result)
        self.assertRegex(result, r"les (\d+) premiere\(s\)[\s\S]*OFFSET \1 ROWS")

    def test_run_select_rejects_dml(self) -> None:
        result = run_select("DELETE FROM SDATRG.MOUVEMENT")
        self.assertIn("Rejete", result)

    def test_check_grain_detects_duplicates(self) -> None:
        # DEVISE vaut 'EUR' pour presque tous les mouvements (quelques USD et CHF).
        result = check_grain("SDATRG.MOUVEMENT", ["devise"])
        self.assertIn("doublons", result.lower())

    def test_check_grain_on_a_true_key_has_no_duplicates(self) -> None:
        result = check_grain("SDATRG.MOUVEMENT", ["id_mouvement"])
        self.assertNotIn("doublons", result.lower())

    def test_check_grain_rejects_an_unsafe_filter(self) -> None:
        result = check_grain("SDATRG.MOUVEMENT", ["id_mouvement"], where="1=1; DROP TABLE x")
        self.assertIn("Rejete", result)

    def test_describe_table_profiles_each_column_on_a_sample(self) -> None:
        result = describe_table("SDETRG.P_TIERS")
        self.assertIn("Lignes :", result)
        self.assertNotIn("blocs", result)
        self.assertRegex(result, r"\| `SEGMENT` \| VARCHAR2 \| \w+ \|.*null")
        # Une vue : le profil porte sur sa table (SAMPLE refuse, ou accepte, selon la vue).
        self.assertIn("Lignes :", describe_table("SDEINT.V_P_TIERS"))

    def test_describe_table_names_the_operations_writing_the_table(self) -> None:
        # init.sql : P_TIERS est ecrite par SDE_LOAD.P_TIERS op 1, plus une version perimee.
        result = describe_table("SDEINT.V_P_TIERS")
        self.assertIn("| SDE_LOAD | P_TIERS | 1 | Alimente P_TIERS (version courante) |", result)
        self.assertNotIn("Version perimee", result)
        self.assertIn("Aucune operation du framework", describe_table("SDAINT.V_TIERS"))

    def test_expired_operation_versions_and_sda_operations_are_not_read(self) -> None:
        # init.sql : P_TIERS a une version perimee (fin de validite en 2020) ; SDA sans framework.
        self.assertNotIn("Version perimee", get_operation("P_TIERS"))
        self.assertIn("Aucune operation", list_operations("SDA_LOAD"))

    def test_get_operation_reads_the_int_view(self) -> None:
        result = get_operation("P_TIERS")
        self.assertIn("SDE_LOAD.P_TIERS op 1 -> `P_TIERS`", result)
        self.assertIn("FROM SDAINT.V_TIERS", result)

    def test_search_sql_finds_a_table_read_in_the_sql(self) -> None:
        result = search_sql("SDAINT.V_MOUVEMENT")
        self.assertIn("P_FLUX", result)

    def test_list_operations_of_a_chain(self) -> None:
        result = list_operations("SDE_LOAD")
        self.assertIn("| SDE_LOAD | P_FLUX | 2 |", result)


if __name__ == "__main__":
    unittest.main()
