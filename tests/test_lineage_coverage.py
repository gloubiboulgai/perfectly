"""Couverture du lignage colonne : mesure d'une operation analysee et resumes, sans base."""

import json
import tempfile
import unittest
from collections import Counter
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
        rows.append(analyze(("CH", "V", 1, None, "V", "INSERT INTO V (A) SELECT ID FROM SDESTG.X")))
        trac = {"T": {"P_TIERS", "P_OUBLIEE"}, "SANS_OP": {"P_TIERS"}, "V": {"X"}}
        self.assertEqual(cov.trac_gaps(rows, trac), [
            ("CH", "T", "lue_non_declaree", "P_FLUX", ""),  # lue, meme pour filtrer
            ("CH", "T", "lue_non_declaree", "TMP", ""),  # STG aussi : TRAC declare tout
            ("CH", "T", "declaree_non_lue", "P_OUBLIEE", ""),
            ("CH", "U", "cible_absente_de_trac", "", ""),
            ("CH", "V", "ok", "", ""),  # sans ecart : la cible est listee quand meme
            ("", "SANS_OP", "cible_sans_operation", "", ""),
        ])  # fmt: skip

    def test_a_declared_source_may_be_read_by_an_operation_that_failed(self) -> None:
        rows = [analyze(op("BEGIN NULL; END;")), analyze(op("SELECT * FROM V_P_TIERS", nr=2))]
        gaps = cov.trac_gaps(rows, {"T": {"P_TIERS", "P_FLUX"}})
        detail = "1 operation(s) de la cible non analysee(s)"
        self.assertEqual(gaps, [("CH", "T", "declaree_non_lue", "P_FLUX", detail)])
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
        self.assertEqual((out / "colonnes.csv").read_text(encoding="utf-8").splitlines(), [
            "table,colonne,etat,detail,chaine,rupture,chaine_filtres,rupture_filtres,suppose,"
            "candidats",
            # V_P_TIERS, vue non analysee ici : rien ne l'ecrit, hors SDATRG/SDAINT -> coupee.
            "SDETRG.T,A,source,,coupee,\"SDEINT.V_P_TIERS.ID_TIERS (lue, jamais ecrite : "
            "ecrivain hors corpus)\",coupee,\"SDEINT.V_P_TIERS.ID_TIERS (lue, jamais ecrite : "
            "ecrivain hors corpus)\",seul_candidat,SDETRG.T (seul candidat)",
            "SDETRG.T,B,source,,coupee,\"SDEINT.V_P_TIERS.NOM (lue, jamais ecrite : "
            "ecrivain hors corpus)\",coupee,\"SDEINT.V_P_TIERS.NOM (lue, jamais ecrite : "
            "ecrivain hors corpus)\",seul_candidat,SDETRG.T (seul candidat)",
            "SDETRG.T,C,non_ecrite,,coupee,SDETRG.T.C (non_ecrite),coupee,"
            "SDETRG.T.C (non_ecrite),non,",
            "SDETRG.T_DL,ID,constante,1,complete,,complete,,seul_candidat,"
            "SDETRG.T_DL (seul candidat)",
            "SDETRG.T_DL,DL_DATE,constante,SYSDATE,complete,,complete,,seul_candidat,"
            "SDETRG.T_DL (seul candidat)",
        ])  # fmt: skip
        self.assertEqual((out / "chaines_etl.csv").read_text(encoding="utf-8").splitlines()[1],
                         "CH,3,0,2,5,80,0,0,80,80,40,40,1 x SDETRG.T.C (non_ecrite),"
                         "2 x hors corpus ; 1 x CH,,SDEINT.V_P_TIERS")  # fmt: skip
        self.assertEqual((out / "trac_ecarts.csv").read_text(encoding="utf-8").splitlines(), [
            "chaine,cible,ecart,table,detail",
            "CH,T,declaree_non_lue,P_FLUX,",
            "CH,T_DL,cible_absente_de_trac,,",
        ])  # fmt: skip
        summary = (out / "summary.txt").read_text(encoding="utf-8")
        self.assertIn("chacune comptee une fois : 5 (2 tables)", summary)
        self.assertIn("2 x SDETRG.T_DL : ID, DL_DATE", summary)
        self.assertIn("T <- P_FLUX", summary)
        self.assertIn("  SDE           5        40%", summary)
        self.assertIn("premier run", summary)
        self.assertEqual(
            json.loads((out / "metrics.json").read_text(encoding="utf-8"))["chaines_completes_pct"],
            40,
        )
        self.assertTrue((out / "preflight.txt").exists())

    def test_declared_sources_read_the_view_without_validity_filter(self) -> None:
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
        self.assertNotIn("validity_end_date", seen[0])  # absente de V_M_TRAC_DATA_ALL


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
    def test_a_chain_is_complete_once_it_reaches_sdatrg_or_sdaint(self) -> None:
        rows = [
            edge_row("VUE.V", ["SDATRG.SRC.X", "SDEINT.V.X", "valeur"]),
            edge_row("C.F.1", ["SDEINT.V.X", "DMDTRG.F.A", "valeur"],
                     ["SDESTG.ORPHELINE.Y", "DMDTRG.F.B", "valeur"],
                     suppositions={"SDEINT.V": ["SDEINT.V", "DMDINT.V"]}),
        ]  # fmt: skip
        states: cov.States = {
            "SDEINT.V": {"X": ("source", "")},
            "DMDTRG.F": {"A": ("source", ""), "B": ("source", "")},
        }
        chain = cov.chains(cov.upstream(rows), states)
        guess = frozenset({("SDEINT.V", ("SDEINT.V", "DMDINT.V"))})
        self.assertEqual(chain["SDEINT.V.X"], ("", frozenset()))  # SDATRG : donnee brute
        self.assertEqual(chain["DMDTRG.F.A"], ("", guess))
        # Une table de travail d'un flux que rien n'ecrit coupe la chaine : STG n'est pas une fin.
        rupture = "SDESTG.ORPHELINE.Y (lue, jamais ecrite : ecrivain hors corpus)"
        self.assertEqual(chain["DMDTRG.F.B"], (rupture, frozenset()))
        self.assertEqual((cov.doubt(guess), cov.describe(guess)),
                         ("oui", "SDEINT.V parmi SDEINT.V, DMDINT.V"))  # fmt: skip

    def test_the_first_break_upstream_is_reported_and_a_cycle_ends(self) -> None:
        rows = [
            edge_row("C.F.1", ["SDETRG.A.X", "SDETRG.B.X", "valeur"]),
            edge_row("C.F.2", ["SDETRG.B.X", "SDETRG.A.X", "valeur"],
                     ["SDETRG.C.X", "SDETRG.A.X", "valeur"]),
        ]  # fmt: skip
        states: cov.States = {
            "SDETRG.A": {"X": ("source", "")},
            "SDETRG.B": {"X": ("source", "")},
            "SDETRG.C": {"X": ("echec", "C.F.9 (erreur)")},
        }
        chain = cov.chains(cov.upstream(rows), states)
        self.assertEqual(chain["SDETRG.B.X"][0], "SDETRG.C.X (echec : C.F.9 (erreur))")

    def test_each_column_is_climbed_once_even_through_loops(self) -> None:
        # Chargements incrementaux : T_i lit T_i-1 et filtre sur sa propre cle (NOT EXISTS), une
        # boucle par table. Sans memoire des boucles, la remontee doublait a chaque table.
        rows, states = [], {}
        for i in range(1, 21):
            source, table = "SDATRG.T0" if i == 1 else f"SDETRG.T{i - 1}", f"SDETRG.T{i}"
            rows.append(edge_row(f"C.F.{i}", [f"{source}.X", f"{table}.X", "valeur"],
                                 [f"{source}.K", f"{table}.K", "valeur"],
                                 [f"{source}.K", f"{table}.*", "jointure"],
                                 [f"{table}.K", f"{table}.*", "filtre"]))  # fmt: skip
            states[table] = {"X": ("source", ""), "K": ("source", "")}
        visits: Counter[str] = Counter()

        def stop(node: str) -> bool:
            visits[node] += 1
            return cov.is_end(node)

        walk = cov.walker(cov.upstream(rows), states, filters=True, stop=stop)
        self.assertEqual(walk("SDETRG.T20.X")[0], "")
        self.assertLessEqual(max(visits.values()), 6)  # une fois par lien qui y mene

    def test_a_column_that_only_reads_itself_breaks_the_chain(self) -> None:
        rows = [
            edge_row("C.F.1", ["SDATRG.S.X", "SDETRG.T.X", "valeur"]),
            edge_row("C.F.2", ["SDETRG.T.X", "SDETRG.T.X", "valeur"]),  # incremental : T lit T
            # Une vue lue a la place de sa table, sans droit dessus : elle se lit elle-meme.
            edge_row("VUE.SDEINT.V_U", ["SDEINT.V_U.X", "SDEINT.V_U.X", "valeur"]),
            edge_row("C.F.3", ["SDEINT.V_U.X", "DMDTRG.F.X", "valeur"]),
        ]
        states: cov.States = {
            t: {"X": ("source", "")} for t in ("SDETRG.T", "SDEINT.V_U", "DMDTRG.F")
        }
        chain = cov.chains(cov.upstream(rows), states)
        self.assertEqual(chain["SDETRG.T.X"][0], "")  # SDATRG.S.X aussi : complete
        self.assertEqual(chain["DMDTRG.F.X"][0], "SDEINT.V_U.X (ne lit qu'elle-meme)")

    def test_with_filters_the_chain_also_climbs_the_columns_that_choose_the_rows(self) -> None:
        unfollowed = edge_row("C.F.2", ["SDATRG.S.X", "DMDTRG.G.A", "valeur"])
        unfollowed["ecrites_sans_source"] = [["DMDTRG.G.*", "non_resolue", "CODE"]]
        rows = [
            edge_row("C.F.1", ["SDATRG.S.X", "DMDTRG.F.A", "valeur"],
                     ["SDESTG.ORPH.K", "DMDTRG.F.*", "filtre"]),
            unfollowed,
        ]  # fmt: skip
        states = {"DMDTRG.F": {"A": ("source", "")}, "DMDTRG.G": {"A": ("source", "")}}
        graph = cov.upstream(rows)
        self.assertEqual(cov.chains(graph, states)["DMDTRG.F.A"][0], "")  # ses valeurs suffisent
        filtered = cov.chains(graph, states, filters=True)
        self.assertEqual(
            filtered["DMDTRG.F.A"][0], "SDESTG.ORPH.K (lue, jamais ecrite : ecrivain hors corpus)"
        )
        self.assertEqual(filtered["DMDTRG.G.A"][0], "DMDTRG.G.* (filtre non suivi : CODE (C.F.2))")

    def test_a_column_whose_table_has_an_operation_not_analyzed_is_not_proven(self) -> None:
        build.init(COLUMNS)
        rows = [
            analyze(op("INSERT INTO T (A) SELECT ID_TIERS FROM SDEINT.V_P_TIERS")),
            analyze(op("BEGIN UPDATE T SET A = 1; END;", nr=2)),  # ecrit peut-etre A
        ]
        states = cov.column_states(rows, COLUMNS)
        self.assertEqual(
            states["SDETRG.T"]["A"], ("source_partielle", "CH.T.2 (non_analysable:plsql)")
        )
        self.assertEqual(states["SDETRG.T"]["B"][0], "echec")
        rupture = cov.chains(cov.upstream(rows), states)["SDETRG.T.A"][0]
        self.assertEqual(rupture, "SDETRG.T.A (source_partielle : CH.T.2 (non_analysable:plsql))")

    def test_a_column_fed_only_by_itself_names_the_operations_not_analyzed(self) -> None:
        build.init(COLUMNS)
        rows = [
            analyze(op("INSERT INTO T (A, B) SELECT A, SYSDATE FROM T")),  # historisation
            analyze(op("BEGIN INSERT INTO T (A) SELECT 1 FROM DUAL; END;", nr=2)),
        ]
        states = cov.column_states(rows, COLUMNS)
        self.assertEqual(
            states["SDETRG.T"]["A"], ("auto_alimentee", "CH.T.2 (non_analysable:plsql)")
        )
        rupture = cov.chains(cov.upstream(rows), states)["SDETRG.T.A"][0]
        self.assertEqual(rupture, "SDETRG.T.A (auto_alimentee : CH.T.2 (non_analysable:plsql))")

    def test_metrics_are_compared_to_the_previous_run(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with mock.patch.object(cov, "OUT", Path(folder.name)):
            self.assertIn("premier run", cov.write_metrics({"colonnes": 3, "ecarts_trac": 1}))
            text = cov.write_metrics({"colonnes": 4, "ecarts_trac": 1})
        self.assertEqual(text, "Evolution depuis le run precedent :\n  colonnes : 3 -> 4")


class EtlChainTests(unittest.TestCase):
    def test_each_etl_chain_is_measured_on_its_own_then_end_to_end(self) -> None:
        rows = [
            edge_row("SDA_X.F.1", ["SDASTG.RAW.X", "SDATRG.S.X", "valeur"]),
            edge_row("VUE.SDEINT.V_S.0", ["SDATRG.S.X", "SDEINT.V_S.X", "valeur"]),
            edge_row("SDE_A.F.1", ["SDEINT.V_S.X", "SDESTG.W.X", "valeur"]),
            edge_row("SDE_A.F.2", ["SDESTG.W.X", "SDETRG.P.X", "valeur"],
                     ["SDESTG.MANQUE.Y", "SDETRG.P.Y", "valeur"]),  # STG que rien n'ecrit
            edge_row("DMD_B.F.1", ["SDETRG.P.X", "DMDTRG.F.A", "valeur"],
                     ["SDETRG.P.Y", "DMDTRG.F.B", "valeur"]),
            edge_row("DMD_B.FIN_DE_CHAINE.1") | {"statut": "sans_cible"},
        ]  # fmt: skip
        source = ("source", "")
        states: cov.States = {
            "SDATRG.S": {"X": source},
            "SDEINT.V_S": {"X": source},
            "SDESTG.W": {"X": source},
            "SDETRG.P": {"X": source, "Y": source},
            "DMDTRG.F": {"A": source, "B": source},
        }
        graph = cov.upstream(rows)
        chain, filtered = cov.chains(graph, states), cov.chains(graph, states, filters=True)
        writers = cov.writers_of(rows)
        report = {r["chaine"]: r for r in cov.etl_chains(rows, states, graph, writers, chain,
                                                          filtered)}  # fmt: skip
        # Une vue n'est d'aucune chaine ETL.
        self.assertEqual(sorted(report), ["DMD_B", "SDA_X", "SDE_A"])
        rupture = "SDESTG.MANQUE.Y (lue, jamais ecrite : ecrivain hors corpus)"
        self.assertEqual(report["SDE_A"]["ruptures_internes"], "")  # coupee hors de la chaine
        self.assertEqual(
            {k: report["SDE_A"][k] for k in ("tables", "colonnes", "complete", "bout_en_bout",
                                              "coupee_par", "amont", "entrees_orphelines")},
            {"tables": 2, "colonnes": 3, "complete": 100, "bout_en_bout": 67,
             "coupee_par": "1 x hors corpus", "amont": "SDA_X",  # a travers la vue
             "entrees_orphelines": "SDESTG.MANQUE"},
        )  # fmt: skip
        # DMD_B : complete jusqu'a ses entrees (SDETRG.P), coupee plus haut, sur SDESTG.MANQUE.
        self.assertEqual(
            {k: report["DMD_B"][k] for k in ("operations", "colonnes", "complete",
                                              "bout_en_bout", "amont")},
            {"operations": 2, "colonnes": 2, "complete": 100, "bout_en_bout": 50, "amont": "SDE_A"},
        )  # fmt: skip
        self.assertEqual(chain["DMDTRG.F.B"][0], rupture)
        self.assertEqual(cov.owner(rupture, writers), "hors corpus")
        self.assertEqual(cov.owner("SDETRG.P.Y (sans source connue)", writers), "SDE_A")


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
        self.assertNotIn("cible_sans_operation", {kind for _, _, kind, *_ in gaps})
