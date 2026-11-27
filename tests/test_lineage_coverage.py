"""Couverture du lignage colonne : analyse d'une operation et resume, sans base."""

import json
import signal
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Self
from unittest import mock

from tests.oracle_env import require_oracle
from vivia import lineage_coverage as cov

COLUMNS = {
    "SDEINT": {"V_P_TIERS": {"ID_TIERS": "NUMBER", "NOM": "VARCHAR2", "CD_SEG": "VARCHAR2"}},
    "SDETRG": {
        "T": {"A": "NUMBER", "B": "VARCHAR2", "C": "VARCHAR2"},
        "T_DL": {"ID": "NUMBER", "DL_DATE": "DATE"},
    },
}
TRAC = {"T": {"P_TIERS"}}


def op(sql: str, cible: str = "T", nr: int = 1) -> tuple:
    return ("CH", "T", nr, None, cible, sql)


class AnalyzeTests(unittest.TestCase):
    def setUp(self) -> None:
        cov.init(COLUMNS, TRAC)

    def test_star_is_expanded_from_the_dictionary_and_matches_trac(self) -> None:
        row = cov.analyze(op("SELECT t.* FROM SDEINT.V_P_TIERS t"))
        self.assertEqual(row["statut"], "ok")
        self.assertEqual((row["colonnes"], row["exactes"], row["etoile"]), (3, 3, 0))
        self.assertEqual(row["hors_trac"], [])  # V_P_TIERS -> P_TIERS, declare dans TRAC

    def test_star_on_an_unknown_table_is_reported_not_guessed(self) -> None:
        row = cov.analyze(op("SELECT * FROM SDESTG.TMP"))
        # Le `*` peut couvrir toutes les colonnes : aucune n'est comptee sans source.
        self.assertEqual((row["colonnes"], row["etoile"], row["sans_source"]), (3, 3, 0))
        self.assertEqual(row["aretes"], [["SDESTG.TMP.*", "SDETRG.T.*", "table"]])
        self.assertEqual(row["inconnues"], ["SDESTG.TMP"])
        self.assertEqual(row["hors_trac"], [])  # un schema STG n'est pas declare dans TRAC

    def test_source_missing_from_trac_is_listed(self) -> None:
        sql = "INSERT INTO T (A) SELECT f.ID FROM SDEINT.V_P_FLUX$CV f"
        self.assertEqual(cov.analyze(op(sql))["hors_trac"], ["P_FLUX"])

    def test_edges_are_kept_with_fully_qualified_names(self) -> None:
        row = cov.analyze(op("INSERT INTO T (A, B) SELECT ID_TIERS, 'x' FROM V_P_TIERS"))
        self.assertEqual(row["aretes"], [["SDEINT.V_P_TIERS.ID_TIERS", "SDETRG.T.A", "valeur"]])
        self.assertEqual(cov.analyze(op("BEGIN NULL; END;"))["aretes"], [])

    def test_a_view_is_analyzed_as_the_operation_that_fills_it(self) -> None:
        view = (
            cov.VIEW,
            "SDETRG.T",
            0,
            None,
            "SDETRG.T",
            "SELECT ID_TIERS, NOM, CD_SEG FROM V_P_TIERS",
        )
        row = cov.analyze(view)
        self.assertEqual(row["statut"], "ok")
        self.assertIn(["SDEINT.V_P_TIERS.NOM", "SDETRG.T.B", "valeur"], row["aretes"])

    def test_a_table_read_only_in_a_filter_is_a_source_of_the_operation(self) -> None:
        sql = (
            "INSERT INTO T (A) SELECT ID_TIERS FROM V_P_TIERS t "
            "WHERE EXISTS (SELECT 1 FROM SDEINT.V_P_FLUX f WHERE f.ID = t.ID_TIERS)"
        )
        row = cov.analyze(op(sql))
        self.assertIn(["SDEINT.V_P_FLUX.ID", "SDETRG.T.*", "filtre"], row["aretes"])
        self.assertEqual(row["hors_trac"], ["P_FLUX"])  # lue, meme seulement pour filtrer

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

    def test_unsupported_sql_and_errors_become_a_status(self) -> None:
        self.assertEqual(cov.analyze(op("BEGIN NULL; END;"))["statut"], "non_analysable:plsql")
        self.assertEqual(
            cov.analyze(op("INSERT ALL INTO T (A) VALUES (1) SELECT 1 FROM DUAL"))["statut"],
            "non_analysable:insert_all",
        )
        row = cov.analyze(op("SELECT FROM WHERE ((("))
        self.assertEqual(row["statut"], "erreur")
        self.assertTrue(row["message"])

    def test_plsql_blocks_are_skipped_even_behind_a_comment_or_a_label(self) -> None:
        for sql in (
            "-- charge du jour\nBEGIN\n  NULL;\nEND;",
            "/* v2 */ BEGIN NULL; END;",
            "<<main>> BEGIN NULL; END;",
            "DECLARE n NUMBER; BEGIN NULL; END;",
            "INSERT INTO T (A) SELECT 1 FROM DUAL;\nBEGIN\n  NULL;\nEND;",
        ):
            with self.subTest(sql=sql):
                self.assertEqual(cov.analyze(op(sql))["statut"], "non_analysable:plsql")

    def test_begin_in_a_comment_or_a_string_is_not_plsql(self) -> None:
        for sql in (
            "-- BEGIN\nINSERT INTO T (A) SELECT 1 FROM DUAL",
            "INSERT INTO T (A) SELECT 'BEGIN' FROM DUAL",
        ):
            with self.subTest(sql=sql):
                self.assertNotEqual(cov.analyze(op(sql))["statut"], "non_analysable:plsql")

    def test_operation_without_target_table(self) -> None:
        """TABLE_CIBLE vide : un INSERT garde sa table, un SELECT seul est signale."""
        job = lambda sql: ("CH", "T", 1, None, None, sql)  # noqa: E731
        row = cov.analyze(job("INSERT INTO SDETRG.T (A) SELECT t.ID_TIERS FROM SDEINT.V_P_TIERS t"))
        self.assertEqual((row["statut"], row["colonnes"], row["cible"]), ("ok", 1, None))
        self.assertEqual(cov.analyze(job("SELECT 1 FROM DUAL"))["statut"], "sans_cible")

    def test_parse_error_reports_the_failing_sql_and_a_groupable_message(self) -> None:
        row = cov.analyze(
            op("INSERT INTO T (A) SELECT t.ID_TIERS FROM #SCHEMA.TABLE t")
        )  # `#` non refermé
        self.assertEqual(row["statut"], "erreur")
        self.assertIn("<HASH>", row["message"])  # pas de ligne/colonne dans le message
        self.assertNotIn("line:", row["message"])
        self.assertIn("«", row["contexte"])
        self.assertIn("#", row["contexte"])
        self.assertNotIn("TPL", row["contexte"])  # le SQL d'origine, pas le SQL masque

    def test_insert_naming_its_table_without_schema_still_matches_the_dictionary(self) -> None:
        # TABLE_CIBLE resolue en SDETRG.T_DL, mais l'INSERT ecrit `INSERT INTO T_DL`.
        row = cov.analyze(
            op("INSERT INTO T_DL (ID) SELECT t.ID_TIERS FROM SDEINT.V_P_TIERS t", "T_DL")
        )
        self.assertEqual((row["colonnes"], row["exactes"], row["sans_source"]), (2, 1, 1))

    def test_unrecognised_hash_forms_are_listed_not_the_usual_ones(self) -> None:
        usual = "SELECT NUM#, #pndate#, '#x y#' FROM #sdestg#.#tab# WHERE a = 1 -- #z q#"
        self.assertEqual(cov.odd_templates(usual), [])
        odd = 'SELECT 1 FROM #sdestg#.#"work_instr"# t, #a-b# u'
        self.assertEqual(cov.odd_templates(odd), ['#"work_instr"#', "#a-b#"])
        row = cov.analyze(op(f"INSERT INTO T (A) {odd}"))
        self.assertEqual(row["templates"], ['#"work_instr"#', "#a-b#"])

    def test_dl_columns_are_counted_apart(self) -> None:
        sql = "INSERT INTO T_DL (ID, DL_DATE) SELECT t.ID_TIERS, SYSDATE FROM SDEINT.V_P_TIERS t"
        row = cov.analyze(op(sql, cible="T_DL"))
        self.assertEqual((row["colonnes"], row["exactes"], row["sans_source"]), (2, 1, 1))
        self.assertEqual((row["dl"], row["dl_avec_source"]), (1, 0))
        self.assertEqual(row["colonnes_sans_source"], ["DL_DATE"])

    def test_analyze_never_raises(self) -> None:
        with mock.patch.object(cov, "_analyze", side_effect=AttributeError("boom")):
            row = cov.analyze(op("SELECT 1 FROM DUAL"))
        self.assertEqual((row["statut"], row["message"]), ("erreur", "AttributeError: boom"))

    def test_bare_target_is_resolved_to_its_unique_trg_schema(self) -> None:
        self.assertEqual(cov.target_of("t"), "SDETRG.T")
        self.assertEqual(cov.target_of("SDETRG.T"), "SDETRG.T")
        self.assertEqual(cov.target_of("INCONNUE"), "INCONNUE")
        self.assertEqual(cov.target_of("C0$T"), "SDETRG.T")  # prefixe du framework retire

    @unittest.skipUnless(hasattr(signal, "setitimer"), "Unix seulement")
    def test_time_limit_interrupts_a_long_analysis(self) -> None:
        with self.assertRaises(cov.Timeout), cov.time_limit(0.05):
            while True:
                pass


class Inline:
    """ProcessPoolExecutor sans processus : meme interface, execute sur place."""

    def __init__(self, workers: int, initializer: Callable[..., None], initargs: tuple) -> None:
        initializer(*initargs)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def map(self, fn: Callable, items: Iterable, chunksize: int = 1) -> Iterator:
        return map(fn, items)


class MainTests(unittest.TestCase):
    def run_main(self, ops: list[tuple], *flags: str) -> Path:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patches = [
            mock.patch.object(cov, "OUT", Path(folder.name)),
            mock.patch.object(cov, "GRAPH", Path(folder.name) / "edges.csv"),
            mock.patch.object(cov, "load", lambda cibles, limit: (ops, COLUMNS, TRAC)),
            mock.patch.object(cov, "ProcessPoolExecutor", Inline),
            mock.patch.object(cov, "view_dependencies", lambda: set()),
            mock.patch.object(sys, "argv", ["vivia-lineage-coverage", *flags]),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        cov.main()
        return Path(folder.name)

    def test_rows_are_written_as_they_come_and_resume_skips_the_done_ones(self) -> None:
        sql = "SELECT t.* FROM SDEINT.V_P_TIERS t"
        ops = [("CH", "F1", 1, None, "T", sql), ("CH", "F2", 1, None, "T", sql)]
        out = self.run_main(ops[:1])
        self.assertEqual(len((out / "report.jsonl").read_text().splitlines()), 1)

        with mock.patch.object(cov, "analyze", wraps=cov.analyze) as analyze:
            self.run_main_again(out, ops)
        self.assertEqual(analyze.call_count, 1)  # seule F2 est analysee
        lines = (out / "report.jsonl").read_text().splitlines()
        self.assertEqual([json.loads(x)["op"] for x in lines], ["CH.F1.1", "CH.F2.1"])

    def test_resume_retries_the_operations_in_error(self) -> None:
        bad = ("CH", "F1", 1, None, "T", "SELECT FROM WHERE (((")
        good = ("CH", "F2", 1, None, "T", "SELECT t.* FROM SDEINT.V_P_TIERS t")
        out = self.run_main([bad, good])
        status = [json.loads(x)["statut"] for x in (out / "report.jsonl").read_text().splitlines()]
        self.assertEqual(status, ["erreur", "ok"])

        with mock.patch.object(cov, "analyze", wraps=cov.analyze) as analyze:
            self.run_main_again(out, [bad, good])
        self.assertEqual(analyze.call_count, 1)  # seule l'operation en erreur est refaite
        lines = (out / "report.jsonl").read_text().splitlines()
        self.assertEqual(sorted(json.loads(x)["op"] for x in lines), ["CH.F1.1", "CH.F2.1"])

    def test_a_full_run_writes_the_graph_a_partial_one_does_not(self) -> None:
        sql = "INSERT INTO T (A) SELECT ID_TIERS FROM V_P_TIERS"
        partial = self.run_main([("CH", "F1", 2, None, "T", sql)], "T")
        self.assertFalse((partial / "edges.csv").exists())
        lines = (self.run_main([("CH", "F1", 2, None, "T", sql)]) / "edges.csv").read_text()
        self.assertEqual(
            lines.splitlines()[1], "SDEINT.V_P_TIERS.ID_TIERS,SDETRG.T.A,CH,F1,2,valeur"
        )

    def test_columns_without_source_are_listed_once_per_table(self) -> None:
        # Deux operations ecrivent T : A par la premiere, B par la seconde ; C par aucune.
        ops = [
            ("CH", "F1", 1, None, "T", "INSERT INTO T (A) SELECT ID_TIERS FROM V_P_TIERS"),
            ("CH", "F1", 2, None, "T", "UPDATE T SET B = (SELECT MAX(NOM) FROM V_P_TIERS)"),
        ]
        out = self.run_main(ops)
        self.assertEqual((out / "sans_source.csv").read_text().splitlines(), ["table,colonne",
                         "SDETRG.T,C"])  # fmt: skip
        summary = (out / "summary.txt").read_text()
        self.assertIn("chacune comptee une fois : 3 (1 tables)", summary)
        self.assertIn("1 x SDETRG.T : C", summary)

    def test_resume_redoes_the_rows_written_before_the_graph(self) -> None:
        good = ("CH", "F2", 1, None, "T", "SELECT t.* FROM SDEINT.V_P_TIERS t")
        out = self.run_main([good])
        row = json.loads((out / "report.jsonl").read_text())
        (out / "report.jsonl").write_text(
            json.dumps({k: v for k, v in row.items() if k != "aretes"}) + "\n"
        )
        with mock.patch.object(cov, "analyze", wraps=cov.analyze) as analyze:
            self.run_main_again(out, [good])
        self.assertEqual(analyze.call_count, 1)

    def run_main_again(self, out: Path, ops: list[tuple]) -> None:
        with (
            mock.patch.object(cov, "OUT", out),
            mock.patch.object(cov, "GRAPH", out / "edges.csv"),
            mock.patch.object(cov, "load", lambda cibles, limit: (ops, COLUMNS, TRAC)),
            mock.patch.object(cov, "ProcessPoolExecutor", Inline),
            mock.patch.object(cov, "view_dependencies", lambda: set()),
            mock.patch.object(sys, "argv", ["vivia-lineage-coverage", "--resume"]),
        ):
            cov.main()


class LoadTests(unittest.TestCase):
    def test_only_the_versions_still_valid_are_read(self) -> None:
        """Operations et sources declarees : validity_end_date > SYSDATE, jamais l'historique."""
        seen: list[str] = []

        def fetch(sql: str, params: dict | None = None, **_: object) -> tuple[list, list]:
            seen.append(sql)
            return [], []

        with (
            mock.patch.object(cov.framework, "select", lambda view, columns: f"<{view}>"),
            mock.patch.object(cov.client, "fetch", fetch),
        ):
            cov.load([], None)
        operations = next(q for q in seen if f"<{cov.framework.OPERATIONS}>" in q)
        trac = next(q for q in seen if f"<{cov.framework.TRAC_DATA}>" in q)
        self.assertIn("validity_end_date > SYSDATE", operations)
        self.assertIn("validity_end_date > SYSDATE", trac)
        self.assertIn("validity_end_date", cov.framework.OPERATION_COLUMNS)
        self.assertTrue(any("all_views" in q for q in seen))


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
        cov.init(COLUMNS, TRAC)
        sql = "SELECT ID_TIERS, NOM FROM V_P_TIERS"
        rows = [cov.analyze((cov.VIEW, "SDETRG.T", 0, None, "SDETRG.T", sql)),
                cov.analyze(op("INSERT INTO T (A) SELECT ID_TIERS FROM V_P_TIERS"))]  # fmt: skip
        self.assertIn("issus des vues, seuls visibles par ALL_DEPENDENCIES (niveau table) : "
                      "2/3 (67%)", cov.summarize(rows))  # fmt: skip


class DatabaseTests(unittest.TestCase):
    """Contre `docker/oracle-test` : lecture des operations, du dictionnaire et de TRAC_DATA."""

    @classmethod
    def setUpClass(cls) -> None:
        require_oracle()

    def test_every_operation_of_the_test_database_is_analyzed(self) -> None:
        ops, columns, trac = cov.load([], None)
        cov.init(columns, trac)
        rows = [cov.analyze(op) for op in ops]
        self.assertTrue(
            any(r["op"].endswith("W_CLIENT_360.4") and r["statut"] == "ok" for r in rows)
        )
        self.assertIn(f"{len(rows)} operations", cov.summarize(rows))
