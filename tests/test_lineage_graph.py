"""Graphe colonne et outils trace_column / find_impacts, sur un graphe ecrit a la main."""

import csv
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vivia.display import Display
from vivia.lineage import graph
from vivia.tools.lineage.find_impacts import find_impacts
from vivia.tools.lineage.get_code_dependencies import get_code_dependencies
from vivia.tools.lineage.trace_column import trace_column

EDGES = [
    ("SDESTG.SRC.X", "SDEINT.V_MID.X", graph.VIEW, "SDEINT.V_MID", 0),
    ("SDEINT.V_MID.X", "SDETRG.T.A", "CH", "F_T", 3),
    ("SDESTG.OTHER.Y", "SDETRG.T.A", "CH", "F_T", 3),
    ("SDETRG.T.A", "SDETRG.T.A", "CH", "F_T", 4),  # chargement incremental : T lit T
    ("SDETRG.T.A", "DMDTRG.R.M", "CH2", "F_R", 1),
    ("SDEINT.T2.C", "DMDTRG.R.N", "CH2", "F_R", 1),
    ("SDETRG.T2.C", "DMDTRG.R.N", "CH2", "F_R", 1),
]


class GraphTests(unittest.TestCase):
    def use(self, edges: list[tuple] | None) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "edges.csv"
        if edges is not None:
            with path.open("w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerows([graph.Edge._fields, *edges])
        patch = mock.patch.object(graph, "GRAPH", path)
        patch.start()
        self.addCleanup(patch.stop)

    def setUp(self) -> None:
        self.use(EDGES)

    def test_the_v2_format_groups_the_links_by_operation(self) -> None:
        up = graph.report("SDETRG.T.A", upstream=True, by_operation=True)
        self.assertIn("Origines : `SDESTG.OTHER.Y`, `SDESTG.SRC.X`", up)
        self.assertIn("### flux F_T op 3 (chaine CH) -> `SDETRG.T`\n- A <- SDEINT.V_MID.X, "
                      "SDESTG.OTHER.Y", up)  # fmt: skip
        self.assertLess(up.index("flux F_T op 3"), up.index("vue SDEINT.V_MID"))  # ordre du lignage
        down = graph.report("SDESTG.SRC.X", upstream=False, by_operation=True)
        self.assertIn("- `SDEINT.V_MID.X` -> A", down)
        same = graph.report("SDETRG.T.A", upstream=True)
        self.assertEqual(up.meta, same.meta)  # l'utilisateur voit le meme graphe

    def test_trace_goes_through_views_and_operations_up_to_the_origins(self) -> None:
        text = trace_column("sdetrg.t.a")
        self.assertIn("Origines : `SDESTG.OTHER.Y`, `SDESTG.SRC.X`", text)
        self.assertIn("- `SDEINT.V_MID.X` <- `SDESTG.SRC.X` — vue SDEINT.V_MID", text)
        self.assertIn("- `SDETRG.T.A` <- `SDEINT.V_MID.X` — flux F_T op 3 (chaine CH)", text)
        self.assertIn("Niveau 2", text)
        self.assertNotIn("Niveau 3", text)  # la boucle T <- T n'est developpee qu'une fois

    def test_every_hop_goes_to_the_table_shown_to_the_user(self) -> None:
        rows = (graph.report("SRC.X", upstream=False).meta or {})["detail"]["rows"]
        self.assertIn([2, "valeur", "SDEINT.V_MID.X", "SDETRG.T.A", "CH", "F_T", 3], rows)
        self.assertIn([3, "valeur", "SDETRG.T.A", "DMDTRG.R.M", "CH2", "F_R", 1], rows)

    def test_the_user_sees_the_value_links_as_a_column_graph(self) -> None:
        meta = graph.report("SDETRG.T.A", upstream=True).meta or {}
        self.assertEqual(meta["view"], "lineage")
        self.assertRegex(meta["title"], r"^Sources de SDETRG\.T\.A \(graphe du .+\)$")
        self.assertEqual(meta["detail"]["title"], meta["title"])  # le meme, en tableau
        nodes = [(n["id"], n["level"], n["zone"], n["table"]) for n in meta["nodes"]]
        self.assertEqual(nodes, [
            ("SDETRG.T.A", 0, "SDE", "SDETRG.T"),
            ("SDEINT.V_MID.X", 1, "SDE", "SDEINT.V_MID"),
            ("SDESTG.OTHER.Y", 1, "SDE", "SDESTG.OTHER"),
            ("SDESTG.SRC.X", 2, "SDE", "SDESTG.SRC"),
        ])  # fmt: skip
        # chaque lien porte son operation, montree au survol
        self.assertIn(["SDESTG.SRC.X", "SDEINT.V_MID.X", "vue SDEINT.V_MID"], meta["edges"])
        self.assertIn(["SDETRG.T.A", "SDETRG.T.A"], [e[:2] for e in meta["edges"]])  # T lit T : ↻
        self.assertEqual(len(meta["detail"]["rows"]), 4)  # tous les liens, a cote du graphe

    def test_impacts_accept_a_name_without_schema(self) -> None:
        text = find_impacts("SRC.X")
        self.assertIn("Impacts de `SDESTG.SRC.X`", text)
        self.assertIn("Colonnes finales : `DMDTRG.R.M`", text)
        self.assertIn("- `SDETRG.T.A` -> `DMDTRG.R.M` — flux F_R op 1 (chaine CH2)", text)

    def test_ends_of_the_graph_say_so(self) -> None:
        self.assertIn("aucune source", trace_column("SDESTG.SRC.X"))
        self.assertIn("aucune operation ni vue ne la lit", find_impacts("DMDTRG.R.M"))

    def test_an_interface_view_names_the_table_the_build_folded_it_into(self) -> None:
        self.assertIn("Sources de `SDETRG.T.A`", trace_column("SDEINT.V_T$C.A"))
        self.assertIn("Sources de `SDETRG.T.A`", trace_column("V_T$C.A"))
        self.assertIn("Sources de `SDETRG.T.A`", trace_column("SDETRG.T$V.A"))  # variante
        self.assertIn("absente du graphe", trace_column("DMDINT.V_T$C.A"))  # pas dans sa zone
        self.assertIn("absente du graphe", trace_column("SDESTG.T.A"))  # schema ecrit garde

    def test_bad_names_explain_what_to_try(self) -> None:
        self.assertIn("ambigu, preciser le schema : SDEINT.T2.C, SDETRG.T2.C", trace_column("T2.C"))
        self.assertIn("Colonnes de la table : SDETRG.T.A", trace_column("SDETRG.T.ZZ"))
        self.assertIn("search_objects", trace_column("NULLE.PART"))
        self.assertIn("TABLE.COLONNE", trace_column("COLONNE"))

    def test_missing_graph_says_how_to_build_it(self) -> None:
        self.use(None)
        self.assertIn("vivia-lineage-build", trace_column("SDETRG.T.A"))

    def test_graph_written_in_cp1252_by_an_older_build_is_read(self) -> None:
        self.use(None)
        edges = "source,target,chain,flow,operation_nr\r\n'ÉCHU',SDETRG.T.A,CH,F_T,1\r\n"
        graph.GRAPH.write_bytes(edges.encode("cp1252"))
        self.assertIn("'ÉCHU'", trace_column("SDETRG.T.A"))

    def test_values_and_rows_touched_are_reported_apart(self) -> None:
        self.use([
            ("SDESTG.CLIENT.STATUT", "SDETRG.P_TIERS.STATUT", "CH", "F_T", 1, "valeur"),
            ("SDESTG.CLIENT.STATUT", "SDETRG.P_TIERS.*", "CH", "F_T", 1, "filtre"),
            ("SDESTG.CLIENT.ID", "SDETRG.P_TIERS.ID", "CH", "F_T", 1, "valeur"),
            ("SDETRG.P_TIERS.ID", "DMDTRG.R.ID", "CH2", "F_R", 1, "valeur"),
        ])  # fmt: skip
        text = find_impacts("CLIENT.STATUT")
        values, rows = text.split("## Lignes touchees")
        self.assertIn("Colonnes finales : `SDETRG.P_TIERS.STATUT`", values)
        self.assertNotIn("DMDTRG.R.ID", values)  # touchee par ses lignes, pas par sa valeur
        self.assertIn("- `SDETRG.P_TIERS` filtree par `SDESTG.CLIENT.STATUT` — flux F_T", rows)
        self.assertIn("Tables alimentees par ces tables (1) : `DMDTRG.R`", rows)

        text = trace_column("R.ID")
        values, rows = text.split("## Filtres")
        self.assertIn("Origines : `SDESTG.CLIENT.ID`", values)
        self.assertIn("- `SDESTG.CLIENT.STATUT` filtre `SDETRG.P_TIERS` — flux F_T", rows)

    def test_a_filter_only_column_has_no_value_impact_but_rows(self) -> None:
        self.use([("SDESTG.CLIENT.STATUT", "SDETRG.P_TIERS.*", "CH", "F_T", 1, "filtre")])
        text = find_impacts("SDESTG.CLIENT.STATUT")
        self.assertIn("Valeurs touchees : aucune.", text)
        self.assertIn("`SDETRG.P_TIERS` filtree par", text)
        shown = graph.report("SDESTG.CLIENT.STATUT", upstream=False)
        self.assertEqual((shown.meta or {})["view"], "table")  # pas de graphe sans valeur
        self.assertTrue((shown.meta or {})["title"].startswith("Impacts de SDESTG.CLIENT.STATUT"))

    def test_a_join_or_a_subquery_filter_names_what_it_touches(self) -> None:
        self.use([
            ("SDESTG.CLIENT.ID", "SDETRG.P_TIERS.*", "CH", "F_T", 1, "jointure"),
            ("SDESTG.SEG.K", "SDETRG.P_TIERS.LIB", "CH", "F_T", 1, "filtre"),
            ("SDETRG.P_TIERS.LIB", "DMDTRG.R.LIB", "CH2", "F_R", 1),
        ])  # fmt: skip
        self.assertIn("`SDETRG.P_TIERS` jointe par", find_impacts("SDESTG.CLIENT.ID"))
        self.assertIn("`SDETRG.P_TIERS.LIB` filtree par", find_impacts("SDESTG.SEG.K"))
        up = trace_column("DMDTRG.R.LIB")
        self.assertIn("`SDESTG.SEG.K` filtre `SDETRG.P_TIERS.LIB`", up)
        self.assertIn("`SDESTG.CLIENT.ID` joint `SDETRG.P_TIERS`", up)  # ses lignes, LIB compris

    def test_a_whole_table_lists_the_impacts_of_every_column(self) -> None:
        self.assertIn("ambigu, preciser le schema : SDEINT.T2.*, SDETRG.T2.*", find_impacts("T2.*"))
        self.assertIn("absente du graphe", find_impacts("NULLE.*"))
        self.use([
            ("SDESTG.CLIENT.ID", "SDESTG.CLIENT.ID", "CH", "F_C", 1),  # CLIENT lit CLIENT
            ("SDESTG.CLIENT.ID", "SDETRG.P_TIERS.ID", "CH", "F_T", 1),
            ("SDESTG.CLIENT.STATUT", "SDETRG.P_TIERS.STATUT", "CH", "F_T", 1),
            ("SDESTG.CLIENT.STATUT", "SDETRG.P_TIERS.*", "CH", "F_T", 1, "filtre"),
            ("SDETRG.P_TIERS.ID", "DMDTRG.R.ID", "CH2", "F_R", 1),
        ])  # fmt: skip
        text = find_impacts("client.*")
        self.assertIn("Impacts de `SDESTG.CLIENT.*`", text)
        self.assertIn("Colonnes finales : `DMDTRG.R.ID`, `SDETRG.P_TIERS.STATUT`", text)
        self.assertIn("- `SDESTG.CLIENT.STATUT` -> `SDETRG.P_TIERS.STATUT` — flux F_T", text)
        self.assertEqual(text.count("`SDESTG.CLIENT.ID` -> `SDETRG.P_TIERS.ID`"), 1)  # une fois
        self.assertIn("`SDETRG.P_TIERS` filtree par `SDESTG.CLIENT.STATUT`", text)
        meta = graph.report("CLIENT.*", upstream=False).meta or {}
        self.assertEqual(meta["nodes"][0]["id"], "SDESTG.CLIENT.*")  # le depart : toute la table

    def test_a_column_behind_an_unexpanded_star_falls_back_to_the_table_level(self) -> None:
        self.use([
            ("X.INCONNUE.*", "SDETRG.T.*", "CH", "F_T", 2, "table"),
            ("SDETRG.T.A", "DMDTRG.R.M", "CH2", "F_R", 1),  # graphe d'avant les filtres
        ])  # fmt: skip
        text = find_impacts("INCONNUE.K")  # colonne jamais nommee : sa table est connue
        self.assertIn("Impacts de `X.INCONNUE.K`", text)
        self.assertIn("niveau table : `*` non developpe", text)
        self.assertIn("Colonnes finales : `DMDTRG.R.M`", text)
        self.assertNotIn("## Lignes touchees", text)
        self.assertIn("`SDETRG.T.*` <- `X.INCONNUE.*`", trace_column("SDETRG.T.A"))
        # Dans le graphe, un lien de toute la table part des colonnes qui l'ont atteint.
        edges = (graph.report("INCONNUE.K", upstream=False).meta or {})["edges"]
        self.assertEqual(
            [e[:2] for e in edges], [["SDETRG.T.*", "DMDTRG.R.M"], ["X.INCONNUE.K", "SDETRG.T.*"]]
        )
        self.assertEqual(edges[0][2], "flux F_R op 1 (chaine CH2)")

    def test_a_long_value_section_never_hides_the_rows(self) -> None:
        wide = [("S.T.K", f"S.U{i}.C", "CH", "F", i, "valeur") for i in range(2000)]
        self.use([*wide, ("S.T.K", "S.V.*", "CH", "F", 1, "filtre")])
        text = find_impacts("S.T.K")
        self.assertIn("liens de plus", text)
        self.assertIn("`S.V` filtree par `S.T.K`", text)

    def test_a_large_lineage_is_summarized_by_chain_then_by_flow(self) -> None:
        self.use([
            *[("S.T.K", f"S.U{i}.C", "CH1", f"F{i % 2}", 1) for i in range(60)],
            *[("S.U0.C", f"D.R{i}.M", "CH2", "F_R", 1) for i in range(10)],
            ("S.T.K", "S.V.*", "CH2", "F_V", 1, "filtre"),
        ])  # fmt: skip
        text = find_impacts("S.T.K")
        self.assertIn("71 liens, trop pour les detailler : resume par chaine", text)
        self.assertIn("| CH1 | 1 | 2 | 60 | 60 | 0 |", text)
        self.assertIn("| CH2 | 2 | 2 | 11 | 10 | 1 |", text)
        self.assertIn('find_impacts("S.T.K", zoom="<zoom>")', text)
        self.assertNotIn("Niveau 1", text)
        self.assertEqual(
            len((graph.report("S.T.K", upstream=False).meta or {})["detail"]["rows"]), 71
        )

        self.assertIn("| CH1.F0 | 1 | 30 | 30 | 0 |", find_impacts("S.T.K", zoom="ch1"))
        text = find_impacts("S.T.K", zoom="CH1.F0")
        self.assertIn("- `S.T.K` -> `S.U0.C` — flux F0 op 1 (chaine CH1)", text)
        self.assertNotIn("S.U1.C", text)

        text = find_impacts("S.T.K", zoom="CH2")
        self.assertIn("Niveau 2", text)
        self.assertNotIn("Niveau 1", text)  # vide dans ce zoom : la distance reste 2
        self.assertIn("`S.V` filtree par `S.T.K`", text)

    def test_an_unknown_zoom_lists_what_exists(self) -> None:
        self.assertIn("Chaines : CH, CH2", find_impacts("SRC.X", zoom="CH9"))
        self.assertIn("Flux de CH2 : CH2.F_R", find_impacts("SRC.X", zoom="CH2.F9"))

    def test_a_view_is_zoomed_with_its_dotted_name(self) -> None:
        shown = graph.report("SDETRG.T.A", upstream=True, zoom="vue.sdeint.v_mid")
        self.assertIn("- `SDEINT.V_MID.X` <- `SDESTG.SRC.X` — vue SDEINT.V_MID", shown)
        self.assertNotIn("F_T", shown)
        meta = shown.meta or {}
        self.assertIn("Sources de SDETRG.T.A, zoom VUE.SDEINT.V_MID (graphe du", meta["title"])
        self.assertEqual(len(meta["detail"]["rows"]), 1)
        self.assertEqual(meta["edges"], [["SDESTG.SRC.X", "SDEINT.V_MID.X", "vue SDEINT.V_MID"]])
        levels = {n["id"]: n["level"] for n in meta["nodes"]}
        self.assertEqual(levels["SDESTG.SRC.X"], 2)  # sa distance dans le lignage entier

    def test_code_dependencies_follow_only_the_columns_really_read(self) -> None:
        # I est alimentee par A (colonne X) et par B (colonne Y) ; T ne lit que I.X, et F filtre
        # les lignes de T. R lit T a travers sa vue d'interface V_T$C, repliee par le build.
        self.use([
            ("SDATRG.A.K", "SDESTG.I.X", "CH", "F_I", 1),
            ("SDATRG.B.K", "SDESTG.I.Y", "CH", "F_I", 1),
            ("SDESTG.I.X", "DMDTRG.T.C", "CH2", "F_T", 1),
            ("SDESTG.I.Y", "DMDTRG.U.D", "CH2", "F_U", 1),
            ("SDATRG.F.K", "DMDTRG.T.*", "CH2", "F_T", 1, "filtre"),
            ("DMDTRG.T.C", "DMDTRG.R.M", "CH3", "F_R", 1),
            ("X.HORS.Z", "DMDTRG.R.M", "CH3", "F_R", 1),
        ])  # fmt: skip
        up = get_code_dependencies("T")
        self.assertIn("## Sources de DMDTRG.T selon le code (lignage colonne du ", up)
        self.assertIn("- Niveau 1 (2) : `SDATRG.F` (SDA), `SDESTG.I` (SDE)", up)  # un filtre compte
        self.assertIn("- Niveau 2 (1) : `SDATRG.A` (SDA)", up)
        self.assertNotIn("`SDATRG.B`", up)  # alimente I.Y, que T ne lit pas
        assert isinstance(up, Display) and up.meta
        ops = {(s, t): op for s, t, op in up.meta["edges"]}  # au survol : les operations du lien
        self.assertTrue(all(op.startswith(("flux ", "vue ")) for op in ops.values()))

        down = get_code_dependencies("SDATRG.B", direction="down")
        self.assertIn("Tables finales (1) : `DMDTRG.U` (DMD)", down)
        self.assertNotIn("`DMDTRG.T`", down)

        down = get_code_dependencies("DMDINT.V_T$C", direction="down")  # la vue : sa table
        assert isinstance(down, Display) and down.meta
        nodes = [n["id"] for n in down.meta["nodes"]]
        self.assertEqual(nodes, ["DMDTRG.T", "DMDTRG.R"])
        title = "Tables alimentees par DMDTRG.T selon le code"
        self.assertTrue(down.meta["title"].startswith(title))
        self.assertIn("- Niveau 1 (1) : `DMDTRG.R` (DMD)", down)
        self.assertIn("`X.HORS` (?)", get_code_dependencies("R"))  # hors des zones de donnees

    def test_code_dependencies_keep_each_schema_apart(self) -> None:
        self.use([
            ("SDATRG.A.K", "SDESTG.T.K", "CH", "F_S", 1),
            ("SDESTG.T.K", "SDETRG.T.K", "CH", "F_T", 1),
        ])  # fmt: skip
        self.assertIn("ambigu, preciser le schema : SDESTG.T, SDETRG.T", get_code_dependencies("T"))
        up = get_code_dependencies("SDETRG.T")
        self.assertIn("- Niveau 1 (1) : `SDESTG.T` (SDE)", up)
        self.assertIn("- Niveau 2 (1) : `SDATRG.A` (SDA)", up)

    def test_code_dependencies_of_an_unknown_table_say_what_to_try(self) -> None:
        self.assertIn("search_objects", get_code_dependencies("NULLE_PART"))
        self.assertIn("Aucune source pour SDESTG.SRC selon le code", get_code_dependencies("SRC"))

    def test_a_wide_graph_is_cut_with_a_count(self) -> None:
        self.use([("S.T.K", f"S.U{i}.C", "CH", "F", i) for i in range(2000)])
        text = find_impacts("S.T.K")
        self.assertLess(len(text), graph.MAX_CHARS + 500)
        self.assertIn("liens de plus", text)


if __name__ == "__main__":
    unittest.main()
