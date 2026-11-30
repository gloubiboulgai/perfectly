"""find_operations, find_tables et describe_operation, sur une documentation ecrite a la main."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vivia import documentation
from vivia.tools.documentation.describe_operation import describe_operation
from vivia.tools.documentation.find_operations import find_operations
from vivia.tools.documentation.find_tables import find_tables


def operation(nr: int, target: str, sources: list[str], summary: str, *steps: object) -> dict:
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
            "purpose": "Vue client consolidee",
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
            "purpose": "Tiers historises",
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

    # --- find_operations -----------------------------------------------------

    def test_une_operation_trouvee_tient_en_un_titre_et_l_extrait_qui_a_matche(self) -> None:
        text = find_operations(["score risque"])
        title = "- DMD_LOAD.F_CLIENT_360 op 1 -> `DMDTRG.W_CLIENT_360`\n"
        self.assertIn(title, text)  # le titre de get_operation, sans la description
        self.assertNotIn("Operation 1", text)
        self.assertIn("  - Calcule le «score» de «risque» de chaque tiers.", text)
        self.assertNotIn("Sources", text)  # le detail : describe_operation
        self.assertIn("describe_operation(flow, operation_nr, chain)", text)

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

    def test_l_extrait_vient_du_resume_plutot_que_d_un_nom_de_table(self) -> None:
        text = find_operations(["tiers"])  # dans le resume et dans `DMDTRG.D_TIERS`
        self.assertIn("  - Calcule le score de risque de chaque «tiers».", text)

    def test_le_resume_compte_plus_que_les_transformations(self) -> None:
        text = find_operations(["risque"])
        self.assertLess(text.index("F_CLIENT_360 op 1"), text.index("P_TIERS op 3"))

    def test_la_syntaxe_fts_du_modele_n_est_pas_interpretee(self) -> None:
        self.assertIn("F_CLIENT_360 op 1", find_operations(['score "risque*', "x:*"]))
        self.assertIn("Aucune operation", find_operations(["score NOT risque"]))  # NOT : un mot
        self.assertIn("Aucun mot", find_operations(["  ", "?!"]))

    def test_un_nouveau_json_est_lu_sans_redemarrer(self) -> None:
        folder = self.use(RISK)
        self.assertIn("Aucune operation", find_operations(["historise"]))
        (folder / "SDE_LOAD.json").write_text(json.dumps(TIERS))
        self.assertIn("P_TIERS op 3", find_operations(["historise"]))

    def test_sans_documentation_l_outil_dit_ou_la_deposer(self) -> None:
        folder = self.use()
        self.assertIn(f"Documentation absente : deposer les <CHAINE>.json dans {folder}/",
                      find_tables(["tiers"]))  # fmt: skip

    def test_une_chaine_au_lieu_d_une_liste_ne_casse_rien(self) -> None:
        loose = operation(4, "SDETRG.P_PAYS", [], "Charge les pays.")
        loose |= {"source_tables": "SDATRG.PAYS, SDATRG.DEVISE", "key_transformations": "ISO 3166"}
        flow = {"name": "P_PAYS", "purpose": "Pays", "operations": [loose]}
        self.use({"name": "SDE_PAYS", "flows": [flow]})
        self.assertIn("P_PAYS op 4", find_operations(["3166"]))
        self.assertIn("- `SDATRG.DEVISE` : source de 1", find_tables(["pays"]))
        self.assertIn("key_transformations : ISO 3166", describe_operation("p_pays", 4))

    # --- find_tables ---------------------------------------------------------

    def test_les_tables_ecrites_passent_avant_les_tables_lues(self) -> None:
        text = find_tables(["risque"])
        lines = text.splitlines()
        self.assertEqual(lines[0], "5 table(s) pour « risque » :")
        self.assertTrue(lines[2].startswith("- `DMDTRG.W_CLIENT_360` : cible de 1 operation(s)"))
        self.assertIn("— DMD_LOAD.F_CLIENT_360 op 1 : Calcule le score de «risque»", lines[2])
        self.assertIn("- `DMDTRG.D_TIERS` : source de 1", text)
        self.assertGreater(text.index("D_TIERS` : source"), text.index("SDETRG.P_TIERS"))

    def test_une_table_ecrite_par_plusieurs_operations_est_comptee_une_fois(self) -> None:
        text = find_tables(["client", "score"])
        self.assertEqual(text.count("`DMDTRG.W_CLIENT_360`"), 1)
        self.assertIn("cible de 2 operation(s)", text)

    # --- describe_operation --------------------------------------------------

    def test_le_detail_d_une_operation_montre_tous_ses_champs(self) -> None:
        text = describe_operation("f_client_360", operation_nr=1, chain="dmd_load")
        self.assertIn("## DMD_LOAD.F_CLIENT_360 op 1 -> `DMDTRG.W_CLIENT_360`\n", text)
        self.assertIn("description : Operation 1", text)  # sur sa ligne, pas dans le titre
        self.assertIn("Flux F_CLIENT_360 : Vue client consolidee", text)
        self.assertIn("summary : Calcule le score de risque", text)
        self.assertIn("source_tables :\n- DMDTRG.D_TIERS\n- DMDTRG.F_OPERATION", text)
        self.assertIn("- SCORE_RISQUE = somme ponderee des impayes", text)
        self.assertNotIn("operation_nr :", text)  # deja dans le titre

    def test_sans_numero_le_flux_tient_en_une_page(self) -> None:
        text = describe_operation("F_CLIENT_360")
        self.assertIn("## Flux DMD_LOAD.F_CLIENT_360\nVue client consolidee", text)
        self.assertIn("op 1 -> `DMDTRG.W_CLIENT_360`\n  - Calcule le score", text)
        self.assertIn("op 2 -> `DMDTRG.W_CLIENT_360`\n  - Purge", text)
        self.assertNotIn("Operation 1", text)  # la description, souvent longue : dans le detail

    def test_un_long_resume_est_coupe_dans_la_vue_du_flux_pas_dans_le_detail(self) -> None:
        long = "Calcule le score " + "et encore un detail " * 20 + "FIN."
        flow = {"name": "P_L", "purpose": "L", "operations": [operation(1, "T", [], long)]}
        self.use({"name": "SDE_L", "flows": [flow]})
        overview = describe_operation("P_L")
        self.assertIn("  - Calcule le score et encore", overview)
        self.assertIn(" …\n", overview)
        self.assertNotIn("FIN.", overview)
        self.assertIn("FIN.", describe_operation("P_L", 1))

    def test_un_champ_inconnu_ou_structure_est_montre(self) -> None:
        rich = operation(5, "SDETRG.P_X", [], "X.", {"column": "MT", "rule": "SUM"})
        rich["grain"] = "un tiers par jour"
        flow = {"name": "P_X", "purpose": "X", "operations": [rich]}
        self.use({"name": "SDE_X", "flows": [flow]})
        text = describe_operation("P_X", 5)
        self.assertIn("grain : un tiers par jour", text)
        self.assertIn('- {"column": "MT", "rule": "SUM"}', text)

    def test_un_flux_inconnu_ou_ambigu_dit_quoi_faire(self) -> None:
        self.assertIn("non documente : chercher avec find_operations", describe_operation("P_Z"))
        twin = json.loads(json.dumps(TIERS)) | {"name": "SDE_BIS"}
        self.use(TIERS, twin)
        self.assertIn("plusieurs chaines (SDE_BIS, SDE_LOAD)", describe_operation("P_TIERS", 3))
        self.assertIn("P_TIERS op 3", describe_operation("P_TIERS", 3, chain="SDE_BIS"))


if __name__ == "__main__":
    unittest.main()
