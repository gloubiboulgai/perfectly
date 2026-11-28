"""Couverture du lignage colonne : mesure d'une operation analysee et resumes, sans base."""

import json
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
    return cov.measure(build.analyze(operation))


class MeasureTests(unittest.TestCase):
    def setUp(self) -> None:
        build.init(COLUMNS)

    def test_star_is_expanded_from_the_dictionary_and_matches_trac(self) -> None:
        row = analyze(op("SELECT t.* FROM SDEINT.V_P_TIERS t"))
        self.assertEqual(row["statut"], "ok")
        self.assertEqual((row["colonnes"], row["exactes"], row["etoile"]), (3, 3, 0))

    def test_star_on_an_unknown_table_is_reported_not_guessed(self) -> None:
        row = analyze(op("SELECT * FROM SDESTG.TMP"))
        # Le `*` peut couvrir toutes les colonnes : aucune n'est comptee sans source.
        self.assertEqual((row["colonnes"], row["etoile"], row["sans_source"]), (3, 3, 0))
        self.assertEqual(row["inconnues"], ["SDESTG.TMP"])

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


class TracTests(unittest.TestCase):
    def setUp(self) -> None:
        build.init(COLUMNS)

    def test_the_tables_read_by_all_operations_of_a_target_are_compared_to_trac(self) -> None:
        rows = [
            analyze(op("INSERT INTO T (A) SELECT ID_TIERS FROM V_P_TIERS t WHERE EXISTS "
                       "(SELECT 1 FROM SDEINT.V_P_FLUX f WHERE f.ID = t.ID_TIERS)")),
            analyze(op("INSERT INTO T (B) SELECT x.K FROM SDESTG.TMP x", nr=2)),
            analyze(("CH", "U", 1, None, "U", "INSERT INTO U (A) SELECT ID FROM SDESTG.X")),
            analyze((build.VIEW, "SDEINT.V", 0, None, "SDEINT.V", "SELECT A FROM SDETRG.T")),
        ]  # fmt: skip
        trac = {"T": {"P_TIERS", "P_OUBLIEE"}, "SANS_OP": {"P_TIERS"}}
        self.assertEqual(cov.trac_gaps(rows, trac), [
            ("T", "lue_non_declaree", "P_FLUX", ""),  # lue, meme seulement pour filtrer
            ("T", "declaree_non_lue", "P_OUBLIEE", ""),  # SDESTG.TMP : STG, pas a declarer
            ("U", "cible_absente_de_trac", "", ""),
            ("SANS_OP", "cible_sans_operation", "", ""),
        ])  # fmt: skip

    def test_a_declared_source_may_be_read_by_an_operation_that_failed(self) -> None:
        rows = [analyze(op("BEGIN NULL; END;")), analyze(op("SELECT * FROM V_P_TIERS", nr=2))]
        gaps = cov.trac_gaps(rows, {"T": {"P_TIERS", "P_FLUX"}})
        detail = "1 operation(s) de la cible non analysee(s)"
        self.assertEqual(gaps, [("T", "declaree_non_lue", "P_FLUX", detail)])
        self.assertIn("T <- P_FLUX  (1 operation(s)", cov.trac_summary(gaps, {"T": set()}))


class MainTests(unittest.TestCase):
    def test_columns_without_source_are_listed_once_per_table_with_their_reason(self) -> None:
        # Deux operations ecrivent T : A par la premiere, B par la seconde ; C par aucune.
        ops = [
            ("CH", "F1", 1, None, "T", "INSERT INTO T (A) SELECT ID_TIERS FROM V_P_TIERS"),
            ("CH", "F1", 2, None, "T", "UPDATE T SET B = (SELECT MAX(NOM) FROM V_P_TIERS)"),
            ("CH", "F2", 1, None, "T_DL", "INSERT INTO T_DL (ID, DL_DATE) SELECT 1, SYSDATE "
                                          "FROM DUAL"),
        ]  # fmt: skip
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        out = Path(folder.name)
        run_build(out, ops)
        with (
            mock.patch.object(cov, "OUT", out),
            mock.patch.object(cov, "REPORT", out / "report.jsonl"),
            mock.patch.object(build, "load", lambda cibles, limit: (ops, COLUMNS)),
            mock.patch.object(cov, "declared_sources", lambda: {"T": {"P_TIERS", "P_FLUX"}}),
            mock.patch.object(cov, "view_dependencies", lambda: set()),
        ):
            cov.main()
        self.assertEqual((out / "colonnes.csv").read_text().splitlines(), [
            "table,colonne,etat,detail,chaine,rupture,suppose,candidats",
            # lue en SDEINT : la chaine y arrive, complete
            "SDETRG.T,A,source,,complete,,seul_candidat,SDETRG.T (seul candidat)",
            "SDETRG.T,B,source,,complete,,seul_candidat,SDETRG.T (seul candidat)",
            "SDETRG.T,C,non_ecrite,,coupee,SDETRG.T.C (non_ecrite),non,",
            "SDETRG.T_DL,ID,constante,1,complete,,seul_candidat,SDETRG.T_DL (seul candidat)",
            "SDETRG.T_DL,DL_DATE,constante,SYSDATE,complete,,seul_candidat,"
            "SDETRG.T_DL (seul candidat)",
        ])  # fmt: skip
        self.assertEqual((out / "trac_ecarts.csv").read_text().splitlines(), [
            "cible,ecart,table,detail",
            "T,declaree_non_lue,P_FLUX,",
            "T_DL,cible_absente_de_trac,,",
        ])  # fmt: skip
        summary = (out / "summary.txt").read_text()
        self.assertIn("chacune comptee une fois : 5 (2 tables)", summary)
        self.assertIn("2 x SDETRG.T_DL : ID, DL_DATE", summary)
        self.assertIn("T <- P_FLUX", summary)
        self.assertIn("  SDE           5        80%", summary)
        self.assertIn("premier run", summary)
        self.assertEqual(
            json.loads((out / "metrics.json").read_text())["chaines_completes_pct"], 80
        )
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
              "inconnues": ["SDESTG.TMP"]}  # fmt: skip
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


class TableCoverageTests(unittest.TestCase):
    def test_each_column_without_source_gets_its_reason(self) -> None:
        build.init(COLUMNS)
        rows = [
            {"op": "C.F.1", "statut": "ok",
             "aretes": [["SDEINT.V_P_TIERS.NOM", "SDETRG.T.A", "valeur"],
                        ["SDEINT.V_P_TIERS.CD_SEG", "SDETRG.T.*", "filtre"]],
             "ecrites_sans_source": [["SDETRG.T.B", "constante", "SYSDATE"]]},
            {"op": "C.F.2", "statut": "ok", "aretes": [["SDESTG.TMP.*", "SDETRG.T_DL.*", "table"]],
             "ecrites_sans_source": []},
            {"op": "C.F.3", "statut": "ok", "aretes": [],
             "ecrites_sans_source": [["SDETRG.T.C", "non_resolue", "seq.x"]]},
            {"op": "C.F.4", "cible": "SDEINT.V_P_TIERS", "statut": "non_analysable:plsql"},
        ]  # fmt: skip
        self.assertEqual(
            cov.column_states(rows, COLUMNS),
            {
                "SDETRG.T": {
                    "A": ("source", ""),
                    "B": ("constante", "SYSDATE"),
                    "C": ("non_resolue", "seq.x (C.F.3)"),
                },
                "SDETRG.T_DL": {
                    "ID": ("derriere_etoile", "SDESTG.TMP"),
                    "DL_DATE": ("derriere_etoile", "SDESTG.TMP"),
                },
                "SDEINT.V_P_TIERS": {
                    c: ("echec", "C.F.4 (non_analysable:plsql)")
                    for c in ("ID_TIERS", "NOM", "CD_SEG")
                },
            },
        )


def edge_row(op: str, *aretes: list[str], suppositions: dict | None = None) -> dict:
    return {"op": op, "cible": None, "statut": "ok", "aretes": list(aretes),
            "ecrites_sans_source": [], "suppositions": suppositions or {}}  # fmt: skip


class ChainTests(unittest.TestCase):
    def test_a_chain_is_complete_once_it_reaches_sde_or_sda_and_carries_its_guesses(self) -> None:
        rows = [
            edge_row("VUE.V", ["DMDSTG.SRC.X", "DMDINT.V.X", "valeur"]),
            edge_row("C.F.1", ["DMDINT.V.X", "DMDTRG.F.A", "valeur"],
                     ["DMDINT.ORPHELINE.Y", "DMDTRG.F.B", "valeur"],
                     ["SDETRG.P.Z", "DMDTRG.F.C", "valeur"],
                     suppositions={"DMDINT.V": ["DMDINT.V", "SDEINT.V"]}),
            edge_row("C.G.1", ["SDESTG.S.Z", "SDETRG.P.Z", "valeur"]),
        ]  # fmt: skip
        states = {
            "DMDINT.V": {"X": ("source", "")},
            "DMDTRG.F": {"A": ("source", ""), "B": ("source", ""), "C": ("source", "")},
            "SDETRG.P": {"Z": ("echec", "C.G.2 (erreur)")},
        }
        chain = cov.chains(rows, states)
        guess = frozenset({("DMDINT.V", ("DMDINT.V", "SDEINT.V"))})
        self.assertEqual(chain["DMDINT.V.X"], ("", frozenset()))  # DMDSTG : source primaire
        self.assertEqual(chain["DMDTRG.F.A"], ("", guess))
        rupture = "DMDINT.ORPHELINE.Y (lue, jamais ecrite : ecrivain hors corpus)"
        self.assertEqual(chain["DMDTRG.F.B"], (rupture, frozenset()))
        self.assertEqual(chain["DMDTRG.F.C"], ("", frozenset()))  # arrivee en SDETRG : complete
        self.assertEqual(chain["SDETRG.P.Z"][0], "SDETRG.P.Z (echec : C.G.2 (erreur))")
        self.assertEqual((cov.doubt(guess), cov.describe(guess)),
                         ("oui", "DMDINT.V parmi DMDINT.V, SDEINT.V"))  # fmt: skip

    def test_the_first_break_upstream_is_reported_and_a_cycle_ends(self) -> None:
        rows = [
            edge_row("C.F.1", ["DMDTRG.A.X", "DMDTRG.B.X", "valeur"]),
            edge_row("C.F.2", ["DMDTRG.B.X", "DMDTRG.A.X", "valeur"],
                     ["DMDTRG.C.X", "DMDTRG.A.X", "valeur"]),
        ]  # fmt: skip
        states = {
            "DMDTRG.A": {"X": ("source", "")},
            "DMDTRG.B": {"X": ("source", "")},
            "DMDTRG.C": {"X": ("echec", "C.F.9 (erreur)")},
        }
        chain = cov.chains(rows, states)
        self.assertEqual(chain["DMDTRG.B.X"][0], "DMDTRG.C.X (echec : C.F.9 (erreur))")

    def test_metrics_are_compared_to_the_previous_run(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with mock.patch.object(cov, "OUT", Path(folder.name)):
            self.assertIn("premier run", cov.write_metrics({"colonnes": 3, "ecarts_trac": 1}))
            text = cov.write_metrics({"colonnes": 4, "ecarts_trac": 1})
        self.assertEqual(text, "Evolution depuis le run precedent :\n  colonnes : 3 -> 4")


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
        rows = [cov.measure(build.analyze(op)) for op in ops]
        self.assertTrue(
            any(r["op"].endswith("W_CLIENT_360.4") and r["statut"] == "ok" for r in rows)
        )
        self.assertIn(f"{len(rows)} operations", cov.summarize(rows))
        gaps = cov.trac_gaps(rows, cov.declared_sources())
        self.assertNotIn("cible_sans_operation", {kind for _, kind, *_ in gaps})
