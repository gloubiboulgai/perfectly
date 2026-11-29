"""Retro-doc sans base ni LLM : Oracle et l'appel au modele sont remplaces par des faux."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vivia import llm
from vivia.retrodoc import cli, collect, sql
from vivia.retrodoc.doc import Colonne, Redaction

OPS = [("SDE_LOAD", "P_TIERS", 1, "P_TIERS", "SELECT ID_TIERS, CD_SEG FROM SDAINT.V_TIERS")]
ANSWERS = {
    sql.TABLES: [
        ("TIERS", "SDATRG.TIERS"),
        ("P_TIERS", "SDETRG.P_TIERS"),
        ("D_TIERS", "DMDTRG.D_TIERS"),
    ],
    # Le framework nomme les tables sans schema ; une vue V_X$C designe la table X.
    sql.TRAC_CURRENT.format(source=sql.TRAC[0]): [
        ("SDE_LOAD", "P_TIERS", "V_TIERS$C"),
        ("DMD_LOAD", "D_TIERS", "P_TIERS"),
        ("DMD_LOAD", "F_OPE", "P_TIERS"),
    ],
    sql.FLOWS[0]: [("SDE_LOAD", "P_TIERS", "DAILY")],
    sql.PK: [("ID_TIERS",)],
    sql.TABLE_COMMENT: [("Tiers historises",)],
    sql.OPERATIONS.format(source=sql.OPS[0]): OPS,
}


def fake_fetch(query: str, params: dict | None = None, max_rows: int = 0) -> tuple[list, list]:
    params = params or {}
    if query == sql.COLUMNS:
        cols = {"P_TIERS": [("ID_TIERS", "NUMBER", None), ("CD_SEG", "VARCHAR2", "segment")]}
        return ["C", "T", "M"], cols.get(params["name"], [("ID_TIERS", "NUMBER", None)])
    if query.startswith("SELECT * FROM"):
        return ["ID_TIERS", "CD_SEG"], [(1, "PRO")]
    return [], ANSWERS[query]


REDACTION = Redaction(
    description="Tiers.",
    grain="une ligne = un tiers",
    colonnes=[Colonne(nom="CD_SEG", description="Segment.", regle_calcul=None, confiance="haute")],
)


class RetrodocTests(unittest.TestCase):
    def setUp(self) -> None:
        profile = {
            "rows": 2000,
            "sampled": True,
            "columns": {
                "ID_TIERS": {"non_null": 2000, "distinct": 2000},
                "CD_SEG": {"non_null": 1500, "distinct": 4},
            },
        }
        for name, fake in (
            ("fetch", fake_fetch),
            ("select", lambda view, cols: view),
            ("profile_of_the_day", lambda owner, table, columns: profile),
        ):
            patcher = mock.patch.object(collect, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.fw = collect.framework()

    def test_strategic_ranks_tables_by_reading_flows(self) -> None:
        self.assertEqual(collect.strategic(self.fw, 5), {"SDETRG.P_TIERS": 2, "SDATRG.TIERS": 1})

    def test_facts_resolve_views_and_name_segments_from_the_glossary(self) -> None:
        facts = collect.facts("SDETRG.P_TIERS", self.fw)
        self.assertEqual(facts["sources"], ["SDATRG.TIERS"])
        self.assertEqual(facts["consommateurs"], ["DMD_LOAD.D_TIERS", "DMD_LOAD.F_OPE"])
        self.assertEqual(facts["producteurs"], [{"flux": "SDE_LOAD.P_TIERS", "frequence": "DAILY"}])
        self.assertEqual(facts["colonnes"][1]["taux_null"], 0.25)
        # Glossaire central : les segments connus sont definis, les autres sont a completer.
        self.assertIn("TIERS", facts["glossaire"])
        self.assertEqual(facts["termes_non_resolus"], ["P", "SEG"])
        self.assertIn("SDAINT.V_TIERS", llm.render(cli.PROMPTS, "table.j2", **facts))

    def test_document_merges_facts_text_and_overrides_and_reuses_the_draft(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with mock.patch.object(cli, "STORE", Path(folder.name)) as store:
            cli.save(store / "overrides" / "SDETRG.P_TIERS.json", {"grain": "corrige"})
            with mock.patch.object(llm, "structured", return_value=REDACTION) as redige:
                cli.document("SDETRG.P_TIERS", self.fw)
                cli.document("SDETRG.P_TIERS", self.fw)
            doc = cli.load(store / "doc" / "SDETRG.P_TIERS.json")
            self.assertEqual(redige.call_count, 1)
            self.assertEqual(doc["grain"], "corrige")
            self.assertEqual(doc["colonnes"]["CD_SEG"]["description"], "Segment.")
            self.assertEqual(doc["colonnes"]["CD_SEG"]["cardinalite"], 4)
            self.assertEqual(doc["termes_non_resolus"], ["P", "SEG"])
            self.assertNotIn("description", doc["colonnes"]["ID_TIERS"])


class CliTests(unittest.TestCase):
    def test_run_without_selection_says_what_to_do(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        fw = {"trac": [], "tables": {}, "frequence": {}}
        with (
            mock.patch.object(cli, "STORE", Path(folder.name)),
            mock.patch.object(collect, "framework", return_value=fw),
            mock.patch("sys.argv", ["vivia-retrodoc", "run"]),
            self.assertRaises(SystemExit) as stop,
        ):
            cli.main()
        self.assertIn("vivia-retrodoc select", str(stop.exception))
