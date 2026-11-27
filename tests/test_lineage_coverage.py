"""Couverture du lignage colonne : mesure d'une operation analysee et resumes, sans base."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.oracle_env import require_oracle
from tests.test_lineage_build import COLUMNS, op, run_build
from vivia.lineage import build
from vivia.lineage import coverage as cov

TRAC = {"T": {"P_TIERS"}}


def analyze(operation: tuple) -> dict:
    return cov.measure(build.analyze(operation), TRAC)


class MeasureTests(unittest.TestCase):
    def setUp(self) -> None:
        build.init(COLUMNS)

    def test_star_is_expanded_from_the_dictionary_and_matches_trac(self) -> None:
        row = analyze(op("SELECT t.* FROM SDEINT.V_P_TIERS t"))
        self.assertEqual(row["statut"], "ok")
        self.assertEqual((row["colonnes"], row["exactes"], row["etoile"]), (3, 3, 0))
        self.assertEqual(row["hors_trac"], [])  # V_P_TIERS -> P_TIERS, declare dans TRAC

    def test_star_on_an_unknown_table_is_reported_not_guessed(self) -> None:
        row = analyze(op("SELECT * FROM SDESTG.TMP"))
        # Le `*` peut couvrir toutes les colonnes : aucune n'est comptee sans source.
        self.assertEqual((row["colonnes"], row["etoile"], row["sans_source"]), (3, 3, 0))
        self.assertEqual(row["inconnues"], ["SDESTG.TMP"])
        self.assertEqual(row["hors_trac"], [])  # un schema STG n'est pas declare dans TRAC

    def test_source_missing_from_trac_is_listed(self) -> None:
        sql = "INSERT INTO T (A) SELECT f.ID FROM SDEINT.V_P_FLUX$CV f"
        self.assertEqual(analyze(op(sql))["hors_trac"], ["P_FLUX"])

    def test_a_table_read_only_in_a_filter_is_a_source_of_the_operation(self) -> None:
        sql = (
            "INSERT INTO T (A) SELECT ID_TIERS FROM V_P_TIERS t "
            "WHERE EXISTS (SELECT 1 FROM SDEINT.V_P_FLUX f WHERE f.ID = t.ID_TIERS)"
        )
        row = analyze(op(sql))
        self.assertIn(["SDEINT.V_P_FLUX.ID", "SDETRG.T.*", "filtre"], row["aretes"])
        self.assertEqual(row["hors_trac"], ["P_FLUX"])  # lue, meme seulement pour filtrer

    def test_an_insert_without_declared_target_keeps_its_table(self) -> None:
        sql = "INSERT INTO SDETRG.T (A) SELECT t.ID_TIERS FROM SDEINT.V_P_TIERS t"
        row = analyze(("CH", "T", 1, None, None, sql))
        self.assertEqual((row["statut"], row["colonnes"], row["cible"]), ("ok", 1, None))

    def test_insert_naming_its_table_without_schema_still_matches_the_dictionary(self) -> None:
        # TABLE_CIBLE resolue en SDETRG.T_DL, mais l'INSERT ecrit `INSERT INTO T_DL`.
        row = analyze(op("INSERT INTO T_DL (ID) SELECT t.ID_TIERS FROM SDEINT.V_P_TIERS t", "T_DL"))
        self.assertEqual((row["colonnes"], row["exactes"], row["sans_source"]), (2, 1, 1))

    def test_dl_columns_are_counted_apart(self) -> None:
        sql = "INSERT INTO T_DL (ID, DL_DATE) SELECT t.ID_TIERS, SYSDATE FROM SDEINT.V_P_TIERS t"
        row = analyze(op(sql, cible="T_DL"))
        self.assertEqual((row["colonnes"], row["exactes"], row["sans_source"]), (2, 1, 1))
        self.assertEqual((row["dl"], row["dl_avec_source"]), (1, 0))
        self.assertEqual(row["colonnes_sans_source"], ["DL_DATE"])

    def test_a_failed_analysis_is_left_as_is(self) -> None:
        row = analyze(op("SELECT FROM WHERE ((("))
        self.assertEqual(row["statut"], "erreur")
        self.assertNotIn("colonnes", row)

    def test_statement_kind_skips_comments_and_parentheses(self) -> None:
        cases = {
            "-- charge\n/* x */ INSERT INTO t SELECT 1 FROM dual": "insert",
            "(SELECT a FROM t)": "select",
            "  with w as (select 1 from dual) select * from w": "select",
            "-- etape 1\nBEGIN NULL; END;": "plsql",
            "ALTER SESSION SET x = 1": "alter",
            "-- rien": "vide",
        }
        for sql, kind in cases.items():
            self.assertEqual(cov.statement_kind(sql), kind, sql)


class MainTests(unittest.TestCase):
    def test_columns_without_source_are_listed_once_per_table(self) -> None:
        # Deux operations ecrivent T : A par la premiere, B par la seconde ; C par aucune.
        ops = [
            ("CH", "F1", 1, None, "T", "INSERT INTO T (A) SELECT ID_TIERS FROM V_P_TIERS"),
            ("CH", "F1", 2, None, "T", "UPDATE T SET B = (SELECT MAX(NOM) FROM V_P_TIERS)"),
        ]
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        out = Path(folder.name)
        run_build(out, ops)
        with (
            mock.patch.object(cov, "OUT", out),
            mock.patch.object(cov, "REPORT", out / "report.jsonl"),
            mock.patch.object(build, "load", lambda cibles, limit: (ops, COLUMNS)),
            mock.patch.object(cov, "declared_sources", lambda: TRAC),
            mock.patch.object(cov, "view_dependencies", lambda: set()),
        ):
            cov.main()
        self.assertEqual((out / "sans_source.csv").read_text().splitlines(), ["table,colonne",
                         "SDETRG.T,C"])  # fmt: skip
        summary = (out / "summary.txt").read_text()
        self.assertIn("chacune comptee une fois : 3 (1 tables)", summary)
        self.assertIn("1 x SDETRG.T : C", summary)
        self.assertTrue((out / "preflight.txt").exists())

    def test_declared_sources_read_only_the_versions_still_valid(self) -> None:
        seen: list[str] = []

        def fetch(sql: str, params: dict | None = None, **_: object) -> tuple[list, list]:
            seen.append(sql)
            return [], []

        with (
            mock.patch.object(cov.framework, "select", lambda view, columns: f"<{view}>"),
            mock.patch.object(cov.client, "fetch", fetch),
        ):
            cov.declared_sources()
        self.assertIn(f"<{cov.framework.TRAC_DATA}>", seen[0])
        self.assertIn("validity_end_date > SYSDATE", seen[0])


class SummaryTests(unittest.TestCase):
    def test_summary_counts_statuses_columns_and_unknown_tables(self) -> None:
        ok = {"op": "C.F.1", "cible": "T", "lignes": 10, "statut": "ok", "secondes": 1.5,
              "colonnes": 4, "exactes": 3, "etoile": 1, "sans_source": 0,
              "inconnues": ["SDESTG.TMP"], "hors_trac": ["X"]}  # fmt: skip
        bad = {"op": "C.F.2", "cible": "T", "lignes": 5, "statut": "erreur", "secondes": 0.1,
               "message": "ParseError: boom"}  # fmt: skip
        skipped = {"op": "C.F.3", "cible": "T", "lignes": 5, "statut": "non_analysable:plsql"}
        text = cov.summarize([ok, bad, skipped])
        self.assertIn("3 operations", text)
        self.assertIn("non_analysable:plsql : 1", text)
        self.assertIn("avec source", text)
        self.assertIn("75%", text)  # 3 colonnes sur 4
        self.assertIn("ParseError: boom", text)
        self.assertIn("hors DL_ : 3/4 avec source (75%)", text)
        self.assertIn("SDESTG.TMP", text)
        self.assertIn("C.F.1 : X", text)


class TableCoverageTests(unittest.TestCase):
    def test_a_column_is_fed_behind_a_star_or_without_source(self) -> None:
        rows = [
            {"op": "C.F.1", "aretes": [["SDEINT.V_P_TIERS.NOM", "SDETRG.T.A", "valeur"],
                                       ["SDEINT.V_P_TIERS.CD_SEG", "SDETRG.T.*", "filtre"]]},
            {"op": "C.F.2", "aretes": [["SDESTG.TMP.*", "SDETRG.T_DL.*", "table"]]},
            {"op": "C.F.3", "statut": "erreur"},
        ]  # fmt: skip
        self.assertEqual(
            cov.column_states(rows, COLUMNS),
            {
                "SDETRG.T": {"A": "source", "B": "sans_source", "C": "sans_source"},
                "SDETRG.T_DL": {"ID": "etoile", "DL_DATE": "etoile"},
            },
        )


class DependenciesTests(unittest.TestCase):
    def test_views_are_compared_to_all_dependencies_at_table_level(self) -> None:
        view = {"op": "VUE.SDETRG.V.0", "cible": "SDETRG.V", "statut": "ok",
                "aretes": [["SDEINT.V_P_TIERS.NOM", "SDETRG.V.A", "valeur"],
                           ["SDETRG.T.A", "SDETRG.V.*", "filtre"]]}  # fmt: skip
        operation = {"op": "C.F.1", "cible": "SDETRG.T", "statut": "ok",
                     "aretes": [["SDEINT.X.A", "SDETRG.T.A", "valeur"]]}  # fmt: skip
        deps = {
            ("SDETRG.V", "SDEINT.V_P_TIERS"),
            ("SDETRG.V", "SDESTG.OUBLIEE"),
            ("SDETRG.V", "SYS.DUAL"),  # bruit, jamais compte
            ("SDETRG.AUTRE", "SDEINT.X"),  # vue non analysee : ignoree
        }
        text = cov.compare_dependencies([view, operation], deps)
        self.assertIn("ALL_DEPENDENCIES (tables lues) : 1, dont 0 en accord complet", text)
        self.assertIn("dictionnaire seul : SDETRG.V <- SDESTG.OUBLIEE", text)
        self.assertIn("lignage seul : SDETRG.V <- SDETRG.T", text)
        self.assertNotIn("DUAL", text)

    def test_summary_gives_the_share_of_links_that_come_from_views(self) -> None:
        build.init(COLUMNS)
        sql = "SELECT ID_TIERS, NOM FROM V_P_TIERS"
        rows = [analyze((build.VIEW, "SDETRG.T", 0, None, "SDETRG.T", sql)),
                analyze(op("INSERT INTO T (A) SELECT ID_TIERS FROM V_P_TIERS"))]  # fmt: skip
        self.assertIn("issus des vues, seuls visibles par ALL_DEPENDENCIES (niveau table) : "
                      "2/3 (67%)", cov.summarize(rows))  # fmt: skip


class DatabaseTests(unittest.TestCase):
    """Contre `docker/oracle-test` : lecture des operations, du dictionnaire et de TRAC_DATA."""

    @classmethod
    def setUpClass(cls) -> None:
        require_oracle()

    def test_every_operation_of_the_test_database_is_analyzed(self) -> None:
        ops, columns = build.load([], None)
        build.init(columns)
        trac = cov.declared_sources()
        rows = [cov.measure(build.analyze(op), trac) for op in ops]
        self.assertTrue(
            any(r["op"].endswith("W_CLIENT_360.4") and r["statut"] == "ok" for r in rows)
        )
        self.assertIn(f"{len(rows)} operations", cov.summarize(rows))
