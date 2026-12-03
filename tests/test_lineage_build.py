"""Construction du graphe colonne : analyse d'une operation, rapport et graphe, sans base."""

import json
import signal
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Self
from unittest import mock

from vivia.lineage import build

COLUMNS = {
    "SDEINT": {"V_P_TIERS": {"ID_TIERS": "NUMBER", "NOM": "VARCHAR2", "CD_SEG": "VARCHAR2"}},
    "SDETRG": {
        "T": {"A": "NUMBER", "B": "VARCHAR2", "C": "VARCHAR2"},
        "T_DL": {"ID": "NUMBER", "DL_DATE": "DATE"},
    },
}


def op(sql: str, cible: str = "T", nr: int = 1) -> tuple:
    return ("CH", "T", nr, None, cible, sql)


class AnalyzeTests(unittest.TestCase):
    def setUp(self) -> None:
        build.init(COLUMNS)

    def test_edges_are_kept_with_fully_qualified_names(self) -> None:
        row = build.analyze(op("INSERT INTO T (A, B) SELECT ID_TIERS, 'x' FROM V_P_TIERS"))
        self.assertEqual(row["aretes"], [["SDEINT.V_P_TIERS.ID_TIERS", "SDETRG.T.A", "valeur"]])
        # Hors du graphe : la colonne ecrite sans source, et ce qui l'ecrit.
        self.assertEqual(row["ecrites_sans_source"], [["SDETRG.T.B", "constante", "'x'"]])
        self.assertEqual(build.analyze(op("BEGIN NULL; END;"))["aretes"], [])

    def test_star_on_an_unknown_table_links_the_whole_tables(self) -> None:
        row = build.analyze(op("SELECT * FROM SDESTG.TMP"))
        self.assertEqual(row["aretes"], [["SDESTG.TMP.*", "SDETRG.T.*", "table"]])

    def test_a_view_is_analyzed_as_the_operation_that_fills_it(self) -> None:
        sql = "SELECT ID_TIERS, NOM, CD_SEG FROM V_P_TIERS"
        row = build.analyze((build.VIEW, "SDETRG.T", 0, None, "SDETRG.T", sql))
        self.assertEqual(row["statut"], "ok")
        self.assertIn(["SDEINT.V_P_TIERS.NOM", "SDETRG.T.B", "valeur"], row["aretes"])

    def test_unsupported_sql_and_errors_become_a_status(self) -> None:
        self.assertEqual(build.analyze(op("BEGIN NULL; END;"))["statut"], "non_analysable:plsql")
        self.assertEqual(
            build.analyze(op("INSERT ALL INTO T (A) VALUES (1) SELECT 1 FROM DUAL"))["statut"],
            "non_analysable:insert_all",
        )
        row = build.analyze(op("SELECT FROM WHERE ((("))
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
                self.assertEqual(build.analyze(op(sql))["statut"], "non_analysable:plsql")

    def test_begin_in_a_comment_or_a_string_is_not_plsql(self) -> None:
        for sql in (
            "-- BEGIN\nINSERT INTO T (A) SELECT 1 FROM DUAL",
            "INSERT INTO T (A) SELECT 'BEGIN' FROM DUAL",
        ):
            with self.subTest(sql=sql):
                self.assertNotEqual(build.analyze(op(sql))["statut"], "non_analysable:plsql")

    def test_a_lone_select_without_target_is_reported(self) -> None:
        row = build.analyze(("CH", "T", 1, None, None, "SELECT 1 FROM DUAL"))
        self.assertEqual(row["statut"], "sans_cible")

    def test_parse_error_reports_the_failing_sql_and_a_groupable_message(self) -> None:
        row = build.analyze(
            op("INSERT INTO T (A) SELECT t.ID_TIERS FROM #SCHEMA.TABLE t")
        )  # `#` non refermé
        self.assertEqual(row["statut"], "erreur")
        self.assertIn("<HASH>", row["message"])  # pas de ligne/colonne dans le message
        self.assertNotIn("line:", row["message"])
        self.assertIn("«", row["contexte"])
        self.assertIn("#", row["contexte"])
        self.assertNotIn("TPL", row["contexte"])  # le SQL d'origine, pas le SQL masque

    def test_unrecognised_hash_forms_are_listed_not_the_usual_ones(self) -> None:
        usual = "SELECT NUM#, #pndate#, '#x y#' FROM #sdestg#.#tab# WHERE a = 1 -- #z q#"
        self.assertEqual(build.odd_templates(usual), [])
        odd = 'SELECT 1 FROM #sdestg#.#"work_instr"# t, #a-b# u'
        self.assertEqual(build.odd_templates(odd), ['#"work_instr"#', "#a-b#"])
        row = build.analyze(op(f"INSERT INTO T (A) {odd}"))
        self.assertEqual(row["templates"], ['#"work_instr"#', "#a-b#"])

    def test_analyze_never_raises(self) -> None:
        with mock.patch.object(build, "_analyze", side_effect=AttributeError("boom")):
            row = build.analyze(op("SELECT 1 FROM DUAL"))
        self.assertEqual((row["statut"], row["message"]), ("erreur", "AttributeError: boom"))

    def test_bare_target_is_resolved_to_its_unique_trg_schema(self) -> None:
        self.assertEqual(build.target_of("t"), "SDETRG.T")
        self.assertEqual(build.target_of("SDETRG.T"), "SDETRG.T")
        self.assertEqual(build.target_of("INCONNUE"), "INCONNUE")
        self.assertEqual(build.target_of("C0$T"), "SDETRG.T")  # prefixe du framework retire

    @unittest.skipUnless(hasattr(signal, "setitimer"), "Unix seulement")
    def test_time_limit_interrupts_a_long_analysis(self) -> None:
        with self.assertRaises(build.Timeout), build.time_limit(0.05):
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


def run_build(folder: Path, ops: list[tuple], *flags: str) -> None:
    """`vivia-lineage-build` sans base ni processus, sorties dans `folder`."""
    with (
        mock.patch.object(build, "REPORT", folder / "report.jsonl"),
        mock.patch.object(build, "GRAPH", folder / "edges.csv"),
        mock.patch.object(build, "load", lambda cibles, limit: (ops, COLUMNS)),
        mock.patch.object(build, "ProcessPoolExecutor", Inline),
        mock.patch.object(sys, "argv", ["vivia-lineage-build", *flags]),
    ):
        build.main()


class MainTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)

    def report(self) -> list[dict]:
        return [
            json.loads(x)
            for x in (self.out / "report.jsonl").read_text(encoding="utf-8").splitlines()
        ]

    def test_rows_are_written_as_they_come_and_resume_skips_the_done_ones(self) -> None:
        sql = "SELECT t.* FROM SDEINT.V_P_TIERS t"
        ops = [("CH", "F1", 1, None, "T", sql), ("CH", "F2", 1, None, "T", sql)]
        run_build(self.out, ops[:1])
        self.assertEqual(len(self.report()), 1)

        with mock.patch.object(build, "analyze", wraps=build.analyze) as analyze:
            run_build(self.out, ops, "--resume")
        self.assertEqual(analyze.call_count, 1)  # seule F2 est analysee
        self.assertEqual([r["op"] for r in self.report()], ["CH.F1.1", "CH.F2.1"])

    def test_resume_retries_the_operations_in_error(self) -> None:
        bad = ("CH", "F1", 1, None, "T", "SELECT FROM WHERE (((")
        good = ("CH", "F2", 1, None, "T", "SELECT t.* FROM SDEINT.V_P_TIERS t")
        run_build(self.out, [bad, good])
        self.assertEqual([r["statut"] for r in self.report()], ["erreur", "ok"])

        with mock.patch.object(build, "analyze", wraps=build.analyze) as analyze:
            run_build(self.out, [bad, good], "--resume")
        self.assertEqual(analyze.call_count, 1)  # seule l'operation en erreur est refaite
        self.assertEqual(sorted(r["op"] for r in self.report()), ["CH.F1.1", "CH.F2.1"])

    def test_resume_redoes_the_rows_of_an_older_format(self) -> None:
        good = ("CH", "F2", 1, None, "T", "SELECT t.* FROM SDEINT.V_P_TIERS t")
        run_build(self.out, [good])
        row = self.report()[0]
        (self.out / "report.jsonl").write_text(
            json.dumps({k: v for k, v in row.items() if k != "suppositions"}) + "\n",
            encoding="utf-8",
        )
        with mock.patch.object(build, "analyze", wraps=build.analyze) as analyze:
            run_build(self.out, [good], "--resume")
        self.assertEqual(analyze.call_count, 1)

    def test_a_full_run_writes_the_graph_a_partial_one_does_not(self) -> None:
        sql = "INSERT INTO T (A) SELECT ID_TIERS FROM V_P_TIERS"
        run_build(self.out, [("CH", "F1", 2, None, "T", sql)], "T")
        self.assertFalse((self.out / "edges.csv").exists())
        run_build(self.out, [("CH", "F1", 2, None, "T", sql)])
        self.assertEqual(
            (self.out / "edges.csv").read_text(encoding="utf-8").splitlines()[1],
            "SDEINT.V_P_TIERS.ID_TIERS,SDETRG.T.A,CH,F1,2,valeur",
        )


class LoadTests(unittest.TestCase):
    def test_only_the_operations_still_valid_are_read_with_the_views(self) -> None:
        seen: list[str] = []

        def fetch(sql: str, params: dict | None = None, **_: object) -> tuple[list, list]:
            seen.append(sql)
            return [], []

        with (
            mock.patch.object(build.framework, "select", lambda view, columns: f"<{view}>"),
            mock.patch.object(build.client, "fetch", fetch),
        ):
            build.load([], None)
        operations = next(q for q in seen if f"<{build.framework.OPERATIONS}>" in q)
        self.assertIn("validity_end_date > SYSDATE", operations)
        self.assertIn("validity_end_date", build.framework.OPERATION_COLUMNS)
        self.assertTrue(any("all_views" in q for q in seen))
