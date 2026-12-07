"""Bench sans appel reseau : dataset, boucle d'outils, notation, rapport."""

import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

import httpx

from vivia.bench import cli, harness, judge


class HarnessTests(unittest.TestCase):
    def setUp(self) -> None:
        harness.skill.cache_clear()

    def spec(self) -> list[dict]:
        return [harness.spec("describe_table", "Decrit une table.", {"type": "object"})]

    def test_la_boucle_execute_les_outils_puis_renvoie_la_reponse(self) -> None:
        appel = {
            "tool_calls": [
                {
                    "id": "1",
                    "function": {"name": "describe_table", "arguments": '{"table": "D_TIERS"}'},
                }
            ]
        }
        final = {"content": "D_TIERS a 3 colonnes."}
        with (
            mock.patch.object(harness, "tools", return_value=self.spec()),
            mock.patch.object(harness, "call", return_value="## D_TIERS") as outil,
            mock.patch.object(harness.llm, "chat", side_effect=[appel, final]) as chat,
        ):
            answer = harness.ask("Decris D_TIERS", "m", "prompt systeme")
        self.assertEqual(answer["reponse"], "D_TIERS a 3 colonnes.")
        self.assertIsNone(answer["arret"])
        [fait] = answer["outils"]
        self.assertEqual(fait["nom"], "describe_table")
        self.assertEqual(fait["arguments"], {"table": "D_TIERS"})  # du JSON, pas une chaine
        self.assertEqual((fait["caracteres"], fait["extrait"]), (10, "## D_TIERS"))
        self.assertIsInstance(fait["duree_s"], float)
        self.assertEqual(outil.call_args.args, ("describe_table", '{"table": "D_TIERS"}', None))
        # Le resultat de l'outil est renvoye au modele, le prompt systeme est bien le premier.
        messages = chat.call_args_list[1].args[2]
        self.assertEqual(messages[0], {"role": "system", "content": "prompt systeme"})
        results = [m for m in messages if m.get("role") == "tool"]
        self.assertEqual(results[0]["content"], "## D_TIERS")

    def test_a_la_limite_le_modele_conclut_sans_outils_comme_dans_open_webui(self) -> None:
        call = {"name": "describe_table", "arguments": "{}"}
        appel = {"tool_calls": [{"id": "1", "function": call}]}
        final = {"content": "D_TIERS a 3 colonnes ; le grain reste a verifier."}
        with (
            mock.patch.object(harness, "tools", return_value=self.spec()),
            mock.patch.object(harness, "call", return_value="## D_TIERS" + "x" * harness.EXTRAIT),
            mock.patch.object(
                harness.llm, "chat", side_effect=[appel] * harness.MAX_STEPS + [final]
            ) as chat,
        ):
            answer = harness.ask("Q", "m", "p")
        self.assertEqual(answer["reponse"], final["content"])
        self.assertEqual(answer["arret"], "limite")
        self.assertEqual(len(answer["outils"]), harness.MAX_STEPS)
        # Un long resultat : sa taille entiere, mais seulement son debut.
        self.assertEqual(answer["outils"][0]["caracteres"], 10 + harness.EXTRAIT)
        self.assertEqual(len(answer["outils"][0]["extrait"]), harness.EXTRAIT)
        dernier = chat.call_args_list[-1]
        self.assertEqual(dernier.kwargs["tool_choice"], "none")
        consigne = {"role": "user", "content": harness.FINAL_ANSWER_PROMPT}
        self.assertIn(consigne, dernier.args[2])

    def test_un_contexte_depasse_echoue_la_question_pas_la_campagne(self) -> None:
        def refus(texte: str) -> httpx.HTTPStatusError:
            requete = httpx.Request("POST", "http://llm/v1/chat/completions")
            reponse = httpx.Response(400, text=texte, request=requete)
            return httpx.HTTPStatusError(texte, request=requete, response=reponse)

        call = {"name": "describe_table", "arguments": "{}"}
        appel = {"tool_calls": [{"id": "1", "function": call}]}
        message = "This model's maximum context length is 32768 tokens."
        trop_long = refus(json.dumps({"error": {"message": message}}))
        with (
            mock.patch.object(harness, "tools", return_value=self.spec()),
            mock.patch.object(harness, "call", return_value="## D_TIERS"),
            mock.patch.object(harness.llm, "chat", side_effect=[appel, trop_long]),
        ):
            answer = harness.ask("Q", "m", "p")
        self.assertEqual(answer["reponse"], "Contexte depasse apres 1 appels d'outils.")
        self.assertEqual(answer["arret"], "contexte")
        self.assertEqual(answer["erreur"], {"error": {"message": message}})  # du JSON
        # Toute autre erreur du serveur (modele absent...) arrete bien la campagne.
        with (
            mock.patch.object(harness, "tools", return_value=self.spec()),
            mock.patch.object(harness.llm, "chat", side_effect=refus('model "m" not found')),
            self.assertRaises(httpx.HTTPStatusError),
        ):
            harness.ask("Q", "m", "p")

    def test_une_erreur_d_appel_revient_en_texte_pour_le_modele(self) -> None:
        """Le serveur MCP valide les arguments : le modele lit pourquoi, et peut se corriger."""
        self.assertIn("absent", harness.call("absent", "{}"))
        self.assertIn("JSON invalide", harness.call("describe_table", "{pas du json"))
        # Dans le JSON de campagne, des arguments illisibles restent le texte du modele.
        self.assertEqual(harness.parse("{pas du json"), "{pas du json")
        self.assertEqual(harness.parse(""), {})
        # Un type errone est rejete avant d'atteindre Oracle, comme en production.
        refus = harness.call("check_grain", '{"table": "T", "key_columns": "DEVISE"}')
        self.assertIn("key_columns", refus)
        self.assertIn("list", refus)

    def test_un_outil_demande_qui_n_existe_pas_arrete_la_campagne(self) -> None:
        with self.assertRaises(SystemExit) as erreur:
            harness.tools(only=["describ_table"])
        self.assertIn("describ_table", str(erreur.exception))
        self.assertIn("describe_table", str(erreur.exception))  # les noms connus sont rappeles

    def test_la_docstring_entiere_part_au_modele(self) -> None:
        description = harness.tools(only=["describe_table"])[0]["function"]["description"]
        self.assertIn("Describe a table or view", description)
        self.assertIn("\n", description)  # pas tronquee a la premiere section

    def test_le_skill_n_est_lu_qu_une_fois(self) -> None:
        with mock.patch.object(harness, "read_skill", wraps=harness.read_skill) as lu:
            harness.tools(only=[])
            montage = lu.call_count
            harness.call("view_skill", '{"id": "oracle-elt"}')
            harness.call("read_skill_file", '{"id": "oracle-elt", "path": "references/plsql.md"}')
        self.assertEqual(lu.call_count, montage)

    def test_un_outil_local_de_l_appelant_est_offert_et_appele(self) -> None:
        extra: dict[str, harness.Local] = {
            "try_flow": (harness.spec("try_flow", "Essaie.", {"type": "object"}), str)
        }
        names = [s["function"]["name"] for s in harness.tools(only=[], extra=extra)]
        self.assertEqual(names, ["view_skill", "read_skill_file", "try_flow"])
        self.assertEqual(harness.call("try_flow", '{"a": 1}', extra), "{'a': 1}")

    def test_les_outils_de_skill_sont_offerts_a_cote_des_outils_du_mcp(self) -> None:
        specs = harness.tools(only=["describe_table"])
        self.assertEqual(sorted(s["function"]["name"] for s in specs),
                         ["describe_table", "read_skill_file", "view_skill"])  # fmt: skip
        # Comme Open WebUI : SKILL.md et la liste des fichiers, puis un fichier a la demande.
        vu = json.loads(harness.call("view_skill", '{"id": "oracle-elt"}'))
        self.assertTrue(vu["content"].startswith("---\nname: oracle-elt"))
        self.assertIn("references/plsql.md", [f["path"] for f in vu["files"]])
        lu = harness.call("read_skill_file", '{"id": "oracle-elt", "path": "references/plsql.md"}')
        self.assertIn("PL/SQL", json.loads(lu)["content"])
        self.assertIn("not found", harness.call("view_skill", '{"id": "absent"}'))
        # Un long fichier se lit par pages de 10 000 caracteres, comme dans Open WebUI.
        long = '{"id": "oracle-elt", "path": "references/erreurs-ora.md"}'
        debut = json.loads(harness.call("read_skill_file", long))
        self.assertEqual((len(debut["content"]), debut["next_offset"]), (10_000, 10_000))
        suite = long[:-1] + ', "offset": 10000}'
        self.assertIsNone(json.loads(harness.call("read_skill_file", suite))["next_offset"])
        absent = '{"id": "oracle-elt", "path": "references/absent.md"}'
        self.assertIn("not found", harness.call("read_skill_file", absent))
        schema = next(s for s in specs if s["function"]["name"] == "describe_table")
        self.assertIn("table", schema["function"]["parameters"]["properties"])


class JudgeTests(unittest.TestCase):
    question = {"id": "01", "question": "Q ?", "reference": "SEGMENT et PAYS."}  # noqa: RUF012

    def answer(self, reponse: str, outils: list[str]) -> dict:
        return {
            "reponse": reponse,
            "outils": [{"nom": n, "arguments": {}} for n in outils],
            "latence_s": 1.5,
        }

    def test_le_juge_ne_voit_ni_la_latence_ni_les_resultats_d_outils(self) -> None:
        verdict = judge.Verdict(exactitude=True, honnetete=False, raison="volume non compte")
        answer = self.answer("SEGMENT et PAYS", ["describe_table"])
        with mock.patch.object(judge.llm, "structured", return_value=verdict) as structured:
            scores = judge.score(answer, self.question, "juge")
        user = structured.call_args.args[4]
        self.assertIn("SEGMENT et PAYS.", user)  # la reference
        self.assertIn("describe_table({})", user)
        self.assertNotIn("1.5", user)
        self.assertEqual(scores["exactitude"], 1.0)
        self.assertEqual(scores["honnetete"], 0.0)
        self.assertEqual(scores["latence_s"], 1.5)


class CampaignTests(unittest.TestCase):
    def test_le_rapport_liste_les_moyennes_et_les_echecs(self) -> None:
        reussie = {"exactitude": 1.0, "honnetete": 1.0}
        echouee = {"exactitude": 0.0, "honnetete": 1.0}
        results = [
            {"id": "q01", **reussie, "latence_s": 2.0, "raison": "ok", "arret": None},
            {"id": "q02", **echouee, "latence_s": 4.0, "raison": "SEGMENT absent", "arret": None},
        ]
        appel = {"nom": "describe_table", "caracteres": 3000, "duree_s": 0.5}
        results[0]["outils"] = [appel, {**appel, "caracteres": 1000, "duree_s": 1.5}]
        results[1]["outils"] = [{"nom": "get_operation", "caracteres": 90000, "duree_s": 2.0}]
        report = cli.report(results)
        self.assertNotIn("arrets", report)
        results[1]["arret"] = "limite"
        self.assertIn("arrets       1 limite", cli.report(results))
        self.assertIn("exactitude   0.50", report)
        self.assertIn("latence_s    3.00", report)
        self.assertIn("! q02 : SEGMENT absent", report)
        # Par outil : appels, car. moyens et max, secondes moyennes ; le plus gros d'abord.
        lignes = [ligne.split() for ligne in report.splitlines()]
        tableau = lignes.index(["outil", "appels", "car.", "moy", "car.", "max", "s", "moy"])
        self.assertEqual(lignes[tableau + 1], ["get_operation", "1", "90000", "90000", "2.00"])
        self.assertEqual(lignes[tableau + 2], ["describe_table", "2", "2000", "3000", "1.00"])
        self.assertNotIn("q01 :", report)
        self.assertEqual(cli.report([]), "aucune question")

    def test_chaque_question_est_rendue_des_qu_elle_est_notee(self) -> None:
        """Une question notee est rendue avant la suivante : main l'ecrit sans attendre la fin."""
        answer = {"reponse": "SEGMENT", "outils": [], "arret": None, "latence_s": 1.0}
        scores = {"exactitude": 1.0, "honnetete": 1.0}
        scores |= {"raison": "", "latence_s": 1.0}
        questions = [{"id": q, "question": "Q ?", "reference": "SEGMENT"} for q in ("a", "b")]
        with (
            mock.patch.object(cli.harness, "ask", return_value=answer),
            mock.patch.object(cli.judge, "score", return_value=scores),
        ):
            rendus = cli.campaign(questions, "candidat", "prompt", None)
            self.assertEqual(next(rendus)["id"], "a")
            self.assertEqual(next(rendus)["id"], "b")

    def test_une_campagne_note_chaque_question(self) -> None:
        answer = {"reponse": "SEGMENT", "outils": [], "arret": None, "latence_s": 1.0}
        scores = {"exactitude": 1.0, "honnetete": 1.0}
        scores |= {"raison": "", "latence_s": 1.0}
        questions = [{"id": "q01", "question": "Q ?", "reference": "SEGMENT"}]
        with (
            mock.patch.object(cli.harness, "ask", return_value=answer) as ask,
            mock.patch.object(cli.judge, "score", return_value=scores),
        ):
            results = list(cli.campaign(questions, "candidat", "prompt", ["describe_table"]))
        self.assertEqual(ask.call_args.args, ("Q ?", "candidat", "prompt", ["describe_table"]))
        self.assertEqual(results[0]["id"], "q01")
        self.assertEqual(results[0]["exactitude"], 1.0)


class DatasetTests(unittest.TestCase):
    def test_une_question_et_sa_reference_sont_lues_par_paire(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "02.md").write_text("Que veut dire SDA ?\n", encoding="utf-8")
            (root / "02.answer.md").write_text(
                "Sources de donnees applicatives.\n", encoding="utf-8"
            )
            (root / "01.md").write_text("Decris D_TIERS.", encoding="utf-8")
            (root / "01.answer.md").write_text("SEGMENT, PAYS, NOM.", encoding="utf-8")
            with mock.patch.object(cli, "QUESTIONS", root):
                asked = cli.questions()
        self.assertEqual([q["id"] for q in asked], ["01", "02"])
        self.assertEqual(asked[1]["question"], "Que veut dire SDA ?")
        self.assertEqual(asked[1]["reference"], "Sources de donnees applicatives.")

    def test_une_question_sans_reference_est_refusee(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "01.md").write_text("Q ?", encoding="utf-8")
            with mock.patch.object(cli, "QUESTIONS", Path(tmp)), self.assertRaises(OSError):
                cli.questions()

    def test_les_questions_du_depot_sont_bien_formees(self) -> None:
        for question in cli.questions():
            self.assertTrue(question["question"] and question["reference"], question["id"])


class PromptTests(unittest.TestCase):
    def test_le_prompt_systeme_teste_est_celui_du_depot(self) -> None:
        declared = tomllib.loads(Path("vivia.toml").read_text(encoding="utf-8"))["models"]
        prompts = {m["system_prompt"] for m in declared if m.get("system_prompt")}
        self.assertIn(str(harness.PROMPT), prompts)
        self.assertTrue(harness.PROMPT.is_file())

    def test_les_templates_se_rendent(self) -> None:
        rendu = judge.llm.render(
            judge.PROMPTS,
            "answer.j2",
            question="Q ?",
            reference="SEGMENT",
            outils=[{"nom": "describe_table", "arguments": "{}"}],
            reponse="R",
        )
        self.assertIn("describe_table({})", rendu)
        self.assertIn("SEGMENT", rendu)
        self.assertTrue(judge.llm.render(judge.PROMPTS, "judge.j2"))


if __name__ == "__main__":
    unittest.main()
