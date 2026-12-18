"""Construction du graphe colonne : analyse d'une operation, rapport et graphe, sans base."""

import copy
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


def run_build(folder: Path, ops: list[tuple], *flags: str, columns: dict = COLUMNS) -> None:
    """`vivia-lineage-build` sans base ni processus, sorties dans `folder`."""
    with (
        mock.patch.object(build, "REPORT", folder / "report.jsonl"),
        mock.patch.object(build, "GRAPH", folder / "edges.csv"),
        mock.patch.object(build, "load", lambda cibles, limit: (ops, columns)),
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

    def test_a_partial_run_redoes_its_operations_and_keeps_the_others(self) -> None:
        sql = "SELECT t.* FROM SDEINT.V_P_TIERS t"
        ops = [("CH1", "F1", 1, None, "T", sql), ("CH2", "F2", 1, None, "T", sql)]
        run_build(self.out, ops)
        with mock.patch.object(build, "analyze", wraps=build.analyze) as analyze:
            run_build(self.out, ops[1:], "CH2")  # `load` simule : seules les operations de CH2
        self.assertEqual(analyze.call_count, 1)  # CH2 refaite, meme reussie
        self.assertEqual([r["op"] for r in self.report()], ["CH1.F1.1", "CH2.F2.1"])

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

    def test_a_star_on_a_work_table_is_expanded_from_the_operation_that_fills_it(self) -> None:
        fill = "CREATE TABLE TMP_X AS SELECT ID_TIERS AS A, NOM AS B FROM SDEINT.V_P_TIERS"
        ops = [("CH", "F1", 1, None, "T", fill), ("CH", "F1", 2, None, "T", "SELECT * FROM TMP_X")]
        run_build(self.out, ops)
        rows = {r["op"]: r for r in self.report()}
        self.assertEqual(
            rows["CH.F1.1"]["aretes"],
            [["SDEINT.V_P_TIERS.ID_TIERS", "SDEINT.TMP_X.A", "valeur"],
             ["SDEINT.V_P_TIERS.NOM", "SDEINT.TMP_X.B", "valeur"]],
        )  # fmt: skip
        self.assertEqual(
            rows["CH.F1.2"]["aretes"],
            [
                ["SDEINT.TMP_X.A", "SDETRG.T.A", "valeur"],
                ["SDEINT.TMP_X.B", "SDETRG.T.B", "valeur"],
            ],
        )
        self.assertNotIn("TMP_X", COLUMNS["SDEINT"])  # le dictionnaire d'origine est intact

    def test_the_report_and_the_graph_name_a_variant_by_its_table(self) -> None:
        columns = COLUMNS | {"SDATRG": {"T": {"A": "NUMBER"}, "T$V": {"A": "NUMBER"}}}
        fill = "INSERT INTO SDATRG.T$V (A) SELECT A FROM SDATRG.T"
        ops = [
            ("CH", "F1", 1, None, "SDATRG.T$V", fill),
            ("CH", "F2", 1, None, "T", "INSERT INTO T (A) SELECT A FROM SDATRG.T$V"),
        ]
        run_build(self.out, ops, columns=columns)
        self.assertEqual([r["aretes"] for r in self.report()], [
            [],  # SDATRG.T -> SDATRG.T$V : la table dans elle-meme
            [["SDATRG.T.A", "SDETRG.T.A", "valeur"]],
        ])  # fmt: skip
        edges = (self.out / "edges.csv").read_text(encoding="utf-8").splitlines()
        self.assertEqual(edges[1:], ["SDATRG.T.A,SDETRG.T.A,CH,F2,1,valeur"])

    def test_a_full_run_writes_the_graph_a_partial_one_does_not(self) -> None:
        sql = "INSERT INTO T (A) SELECT ID_TIERS FROM V_P_TIERS"
        run_build(self.out, [("CH", "F1", 2, None, "T", sql)], "T")
        self.assertFalse((self.out / "edges.csv").exists())
        run_build(self.out, [("CH", "F1", 2, None, "T", sql)])
        self.assertEqual(
            (self.out / "edges.csv").read_text(encoding="utf-8").splitlines()[1],
            "SDEINT.V_P_TIERS.ID_TIERS,SDETRG.T.A,CH,F1,2,valeur",
        )


class FoldViewsTests(unittest.TestCase):
    def test_an_interface_view_is_folded_into_the_table_it_exposes(self) -> None:
        def view(source: str, target: str, kind: str = "valeur") -> build.Edge:
            return build.Edge(source, target, build.VIEW, target.rsplit(".", 1)[0], 0, kind)

        def read(source: str, target: str, kind: str = "valeur") -> build.Edge:
            return build.Edge(source, target, "CH", "F_R", 1, kind)

        edges = [
            view("SDETRG.T.A", "SDEINT.V_T.A"),
            view("SDEINT.V_T.A", "SDEINT.V_T$C.A"),  # une vue d'interface lit l'autre
            view("SDETRG.T.FIN", "SDEINT.V_T$C.*", "filtre"),
            view("SDETRG.U.B", "SDEINT.V_U.B"),  # que rien ne lit
            view("SDESTG.SRC.X", "SDEINT.V_MID.X"),  # n'expose pas de table MID : reste
            read("SDEINT.V_T$C.A", "DMDTRG.R.M"),
            read("SDEINT.V_T$C.A", "DMDTRG.R.*", "jointure"),
            read("SDEINT.V_MID.X", "DMDTRG.R.N"),
        ]
        self.assertEqual(build.fold_views(edges), [
            view("SDESTG.SRC.X", "SDEINT.V_MID.X"),
            read("SDETRG.T.A", "DMDTRG.R.M"),
            read("SDETRG.T.FIN", "DMDTRG.R.*", "filtre"),  # le filtre de la vue, sur la cible
            read("SDETRG.T.A", "DMDTRG.R.*", "jointure"),
            read("SDEINT.V_MID.X", "DMDTRG.R.N"),
        ])  # fmt: skip

    def test_interface_views_that_read_each_other_do_not_loop(self) -> None:
        def view(source: str, target: str) -> build.Edge:
            return build.Edge(source, target, build.VIEW, target.rsplit(".", 1)[0], 0, "valeur")

        reader = build.Edge("SDEINT.V_T$C.A", "DMDTRG.R.M", "CH", "F_R", 1, "valeur")
        edges = [
            view("SDETRG.T.A", "SDEINT.V_T.A"),
            view("SDEINT.V_T$C.A", "SDEINT.V_T.A"),  # V_T et V_T$C se lisent l'une l'autre
            view("SDEINT.V_T.A", "SDEINT.V_T$C.A"),
            reader,
        ]
        self.assertEqual(build.fold_views(edges), [reader._replace(source="SDETRG.T.A")])


class SameTablesTests(unittest.TestCase):
    def test_a_variant_of_a_table_takes_the_name_of_the_table(self) -> None:
        build.init({
            "SDATRG": {"T": {"A": "NUMBER"}, "T$V": {"A": "NUMBER"}, "U$V": {"A": "NUMBER"}},
            "SDEINT": {"V_T": {"A": "NUMBER"}, "V_T$C": {"A": "NUMBER"}},
        })  # fmt: skip
        row = {
            "aretes": [
                ["SDATRG.T$V.A", "SDETRG.R.A", "valeur"],
                ["SDATRG.T$CV.A", "SDETRG.R.*", "filtre"],
                ["SDATRG.T.A", "SDATRG.T$V.A", "valeur"],  # la variante chargee depuis sa table
                ["SDATRG.T.A", "SDATRG.T.A", "valeur"],  # une vraie boucle : T lit T
                ["SDATRG.U$V.A", "SDETRG.R.B", "valeur"],  # pas de table U : reste
                ["SDEINT.V_T$C.A", "SDETRG.R.C", "valeur"],  # vue d'interface : fold_views
            ],
            "ecrites_sans_source": [["SDATRG.T$V.B", "constante", "1"]],
            "statut": "ok",
        }
        same = build.same_tables(row)
        self.assertEqual(same["aretes"], [
            ["SDATRG.T.A", "SDETRG.R.A", "valeur"],
            ["SDATRG.T.A", "SDETRG.R.*", "filtre"],
            ["SDATRG.T.A", "SDATRG.T.A", "valeur"],
            ["SDATRG.U$V.A", "SDETRG.R.B", "valeur"],
            ["SDEINT.V_T$C.A", "SDETRG.R.C", "valeur"],
        ])  # fmt: skip
        self.assertEqual(same["ecrites_sans_source"], [["SDATRG.T.B", "constante", "1"]])
        self.assertNotIn("par_position", same)  # une cle absente le reste
        self.assertEqual(build.same_tables(same), same)  # deja traitee : inchangee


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

    def test_a_partial_run_reads_the_operations_of_its_chains_and_the_views_if_asked(self) -> None:
        asked: list[dict] = []

        def fetch(sql: str, params: dict | None = None, **_: object) -> tuple[list, list]:
            if "all_views" in sql:
                return [], VIEWS
            if "chain_name IN" in sql:
                asked.append(params or {})
            return [], []

        with (
            mock.patch.object(build.framework, "select", lambda view, columns: f"<{view}>"),
            mock.patch.object(build.client, "fetch", fetch),
        ):
            ops, _ = build.load(["ch1", " CH2"], None)
            self.assertEqual(ops, [])  # pas de VUE : aucune vue
            ops, _ = build.load(["CH1", build.VIEW], None)
        self.assertEqual(asked, [{"chaine_0": "CH1", "chaine_1": "CH2"},
                                 {"chaine_0": "CH1", "chaine_1": build.VIEW}])  # fmt: skip
        self.assertEqual([o[1] for o in ops], ["SDEINT.V_T$C", "SDEINT.V_T"])


# Compte sans droit sur SDETRG.T : le dictionnaire n'a que ses vues d'interface, et une table
# de meme nom, visible, dans un autre schema.
HIDDEN = {
    "SDEINT": {"V_T": {"A": "NUMBER", "B": "VARCHAR2"}, "V_T$C": {"A": "NUMBER"}},
    "SDESTG": {"T": {"A": "NUMBER", "B": "VARCHAR2"}},
    "SDATRG": {"SRC": {"A": "NUMBER", "B": "VARCHAR2"}},
    "DMDTRG": {"X": {"A": "NUMBER"}},
}
VIEWS = [
    ("SDEINT", "V_T$C", "SELECT A FROM SDETRG.T WHERE B IS NOT NULL"),
    ("SDEINT", "V_T", "SELECT * FROM SDETRG.T"),
]


class HiddenTableTests(unittest.TestCase):
    def test_a_table_without_rights_takes_the_columns_of_its_bare_view(self) -> None:
        columns = copy.deepcopy(HIDDEN)
        columns["SDEINT"] |= {"V_U$C": {"A": "NUMBER"}, "V_SRC": {}, "V_Z": {}}
        views = [
            *VIEWS,
            # Une jointure : seule la table de meme nom commun que la vue est ajoutee.
            ("SDEINT", "V_U$C", "SELECT u.A FROM SDETRG.U u JOIN SDETRG.W w ON w.A = u.A"),
            ("SDEINT", "V_SRC", "SELECT * FROM SDATRG.SRC"),  # visible : rien a ajouter
            ("SDEINT", "V_Z", "SELECT FROM ((("),  # illisible : ignoree ici, signalee a l'analyse
        ]
        self.assertEqual(build.add_hidden_tables(columns, views), ["SDETRG.T", "SDETRG.U"])
        # Les colonnes de V_T, sans suffixe, meme listee apres V_T$C.
        self.assertEqual(columns["SDETRG"], {"T": HIDDEN["SDEINT"]["V_T"], "U": {"A": "NUMBER"}})
        self.assertEqual(columns["SDATRG"], HIDDEN["SDATRG"])

    def test_the_load_of_a_table_without_rights_reaches_those_who_read_it(self) -> None:
        columns = copy.deepcopy(HIDDEN)
        build.add_hidden_tables(columns, VIEWS)
        build.init(columns)
        ops = [
            (
                "CH",
                "F1",
                1,
                None,
                "SDETRG.T",
                "INSERT INTO T (A, B) SELECT s.A, s.B FROM SDATRG.SRC s",
            ),
            ("CH", "F2", 1, None, "DMDTRG.X", "INSERT INTO X (A) SELECT v.A FROM SDEINT.V_T$C v"),
            ("CH", "F3", 1, None, "DMDTRG.X", "INSERT INTO X (A) SELECT t.A FROM SDETRG.T t"),
            (build.VIEW, "SDEINT.V_T$C", 0, None, "SDEINT.V_T$C", VIEWS[0][2]),
        ]
        rows = [build.analyze(o) for o in ops]
        self.assertEqual(
            [r["aretes"] for r in rows],
            [
                # SDETRG.T, pas SDESTG.T : visible, mais ce n'est pas la table chargee.
                [
                    ["SDATRG.SRC.A", "SDETRG.T.A", "valeur"],
                    ["SDATRG.SRC.B", "SDETRG.T.B", "valeur"],
                ],
                [["SDEINT.V_T$C.A", "DMDTRG.X.A", "valeur"]],
                [["SDETRG.T.A", "DMDTRG.X.A", "valeur"]],  # la table, pas sa vue
                # La vue lit sa table, plus V_T : SDATRG.SRC.A -> SDETRG.T.A -> V_T$C -> X.
                [
                    ["SDETRG.T.A", "SDEINT.V_T$C.A", "valeur"],
                    ["SDETRG.T.B", "SDEINT.V_T$C.*", "filtre"],
                ],
            ],
        )
        self.assertEqual([r["suppositions"] for r in rows], [{}, {}, {}, {}])

    def test_every_view_completes_the_dictionary_even_in_a_partial_run(self) -> None:
        def fetch(sql: str, params: dict | None = None, **_: object) -> tuple[list, list]:
            if "all_views" in sql:
                return [], VIEWS
            if "all_tab_columns" in sql:
                return [], [(o, t, c, d) for o, ts in HIDDEN.items() for t, cs in ts.items()
                            for c, d in cs.items()]  # fmt: skip
            return [], []

        with (
            mock.patch.object(build.framework, "select", lambda view, columns: f"<{view}>"),
            mock.patch.object(build.client, "fetch", fetch),
        ):
            ops, columns = build.load(["X"], None)
        self.assertEqual(ops, [])  # la chaine X, sans VUE : aucune vue
        self.assertEqual(columns["SDETRG"], {"T": HIDDEN["SDEINT"]["V_T"]})
