"""find_operations et find_tables, sur une documentation ecrite a la main."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vivia import documentation
from vivia.tools.documentation.find_operations import find_operations
from vivia.tools.documentation.find_tables import find_tables


def operation(nr: int, target: str, sources: list[str], summary: str, *steps: str) -> dict:
    return {
        "operation_nr": nr,
        "description": f"Operation {nr}",
        "source_tables": sources,
        "target": target,
        "summary": summary,
        "key_transformations": list(steps),
    }


RISK = {
    "name": "DMD_LOAD",
    "summary": {"flow_count": 1, "total_operation_count": 2, "purpose": "Data marts"},
    "flows": [
        {
            "name": "F_CLIENT_360",
            "purpose": "Vue client",
            "operations": [
                operation(
                    1,
                    "DMDTRG.W_CLIENT_360",
                    ["DMDTRG.D_TIERS", "DMDTRG.F_OPERATION"],
                    "Calcule le score de risque de chaque tiers.",
                    "SCORE_RISQUE = somme ponderee des impayes",
                ),
                operation(2, "DMDTRG.W_CLIENT_360", [], "Purge des clients clotures."),
            ],
        }
    ],
}
TIERS = {
    "name": "SDE_LOAD",
    "summary": {"flow_count": 1, "total_operation_count": 1, "purpose": "Sources enrichies"},
    "flows": [
        {
            "name": "P_TIERS",
            "purpose": "Tiers",
            "operations": [
                operation(
                    3,
                    "SDETRG.P_TIERS",
                    ["SDATRG.TIERS"],
                    "Historise les tiers et leur pays de résidence.",
                    "Le risque pays vient du referentiel",
                ),
            ],
        }
    ],
}


class DocumentationTests(unittest.TestCase):
    def use(self, *chains: dict) -> Path:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for chain in chains:
            (Path(folder.name) / f"{chain['name']}.json").write_text(json.dumps(chain))
        patch = mock.patch.object(documentation, "DOCS", Path(folder.name))
        patch.start()
        self.addCleanup(patch.stop)
        return Path(folder.name)

    def setUp(self) -> None:
        self.use(RISK, TIERS)

    def test_une_fiche_donne_de_quoi_lire_le_sql(self) -> None:
        text = find_operations(["score risque"])
        self.assertIn("### F_CLIENT_360 op 1 (chaine DMD_LOAD) -> `DMDTRG.W_CLIENT_360`", text)
        self.assertIn("Sources : `DMDTRG.D_TIERS`, `DMDTRG.F_OPERATION`", text)
        self.assertIn("- SCORE_RISQUE = somme ponderee des impayes", text)
        self.assertIn("get_operation(flow, operation_nr, chain)", text)

    def test_les_mots_d_un_terme_sont_tous_requis_dans_n_importe_quel_ordre(self) -> None:
        self.assertIn("F_CLIENT_360 op 1", find_operations(["risque score"]))
        self.assertIn("Erreur : Aucune operation", find_operations(["score pays"]))

    def test_les_termes_sont_des_synonymes(self) -> None:
        text = find_operations(["purge", "historise"])
        self.assertIn("F_CLIENT_360 op 2", text)
        self.assertIn("P_TIERS op 3", text)

    def test_accents_casse_identifiants_et_pluriels_sont_ignores(self) -> None:
        self.assertIn("P_TIERS op 3", find_operations(["RESIDENCE"]))  # résidence
        self.assertIn("F_CLIENT_360 op 1", find_operations(["calculé"]))
        self.assertIn("F_CLIENT_360 op 1", find_operations(["impaye"]))  # impayes
        self.assertIn("F_CLIENT_360 op 1", find_operations(["SCORE_RISQUE"]))

    def test_le_resume_compte_plus_que_les_transformations(self) -> None:
        text = find_operations(["risque"])
        self.assertLess(text.index("F_CLIENT_360 op 1"), text.index("P_TIERS op 3"))

    def test_la_syntaxe_fts_du_modele_n_est_pas_interpretee(self) -> None:
        self.assertIn("F_CLIENT_360 op 1", find_operations(['score "risque*', "x:*"]))
        self.assertIn("Aucune operation", find_operations(["score NOT risque"]))  # NOT : un mot
        self.assertIn("Aucun mot", find_operations(["  ", "?!"]))

    def test_les_tables_ecrites_passent_avant_les_tables_lues(self) -> None:
        text = find_tables(["risque"])
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("- `DMDTRG.W_CLIENT_360` : cible de 1 operation(s)"))
        self.assertIn("F_CLIENT_360 op 1 : Calcule le score de risque", lines[0])
        self.assertIn("- `SDETRG.P_TIERS` : cible de 1", text)
        self.assertIn("- `DMDTRG.D_TIERS` : source de 1", text)
        self.assertGreater(text.index("D_TIERS` : source"), text.index("SDETRG.P_TIERS"))

    def test_une_table_ecrite_par_plusieurs_operations_est_comptee_une_fois(self) -> None:
        text = find_tables(["client", "score"])
        self.assertEqual(text.count("`DMDTRG.W_CLIENT_360`"), 1)
        self.assertIn("cible de 2 operation(s)", text)

    def test_un_nouveau_json_est_lu_sans_redemarrer(self) -> None:
        folder = self.use(RISK)
        self.assertIn("Aucune operation", find_operations(["historise"]))
        (folder / "SDE_LOAD.json").write_text(json.dumps(TIERS))
        self.assertIn("P_TIERS op 3", find_operations(["historise"]))

    def test_sans_documentation_l_outil_dit_ou_la_deposer(self) -> None:
        folder = self.use()
        self.assertIn(f"Documentation absente : deposer les <CHAINE>.json dans {folder}/",
                      find_tables(["tiers"]))  # fmt: skip


if __name__ == "__main__":
    unittest.main()
