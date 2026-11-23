"""Harnais d'eval sans reseau : chargement du TOML, evaluators, task mockee."""

import unittest
from unittest import mock

from vivia import eval as ev


class QuestionsTests(unittest.TestCase):
    def test_chaque_entree_a_les_cles_attendues(self) -> None:
        questions = ev.load_questions()
        self.assertGreaterEqual(len(questions), 10)
        ids = [q["id"] for q in questions]
        self.assertEqual(len(ids), len(set(ids)))
        for q in questions:
            self.assertTrue(q["question"].strip())
            self.assertTrue(q["attendus"])

    def test_examples_porte_question_attentes_et_id(self) -> None:
        example = ev.examples([{"id": "x", "question": "Q ?", "attendus": ["A"], "outil": "t"}])[0]
        self.assertEqual(example["input"], {"question": "Q ?"})
        self.assertEqual(example["output"], {"attendus": ["A"], "outil": "t"})
        self.assertEqual(example["metadata"], {"id": "x"})


class EvaluatorTests(unittest.TestCase):
    def test_chaines_attendues_est_un_ratio_insensible_a_la_casse(self) -> None:
        output = {"reponse": "La table D_TIERS a 20 lignes"}
        self.assertEqual(ev.chaines_attendues(output, {"attendus": ["d_tiers", "20"]}), 1.0)
        self.assertEqual(ev.chaines_attendues(output, {"attendus": ["D_TIERS", "SEGMENT"]}), 0.5)
        self.assertEqual(ev.chaines_attendues(output, {"attendus": ["absent"]}), 0.0)

    def test_chaines_attendues_neutre_sans_attente(self) -> None:
        self.assertEqual(ev.chaines_attendues({"reponse": ""}, {}), 1.0)

    def test_outil_attendu(self) -> None:
        appele = {"outils": ["vivia_describe_table"]}
        self.assertEqual(ev.outil_attendu(appele, {"outil": "describe_table"}), 1.0)
        self.assertEqual(ev.outil_attendu(appele, {"outil": "run_select"}), 0.0)
        # Aucun appel rapporte, ou aucune attente : neutre, pas un echec.
        self.assertEqual(ev.outil_attendu({"outils": []}, {"outil": "glossary"}), 1.0)
        self.assertEqual(ev.outil_attendu(appele, {"outil": ""}), 1.0)

    def test_latence(self) -> None:
        self.assertEqual(ev.latence({"latence_s": 1.5}), 1.5)
        self.assertEqual(ev.latence({}), 0.0)


class TaskTests(unittest.TestCase):
    def test_ask_reprend_texte_et_outils(self) -> None:
        api = mock.Mock()
        api.call.return_value = {
            "choices": [
                {
                    "message": {
                        "content": "20 lignes",
                        "tool_calls": [{"function": {"name": "describe_table"}}],
                    }
                }
            ]
        }
        result = ev.ask(api, "vivia-dwh", "Decris D_TIERS")
        self.assertEqual(result["reponse"], "20 lignes")
        self.assertEqual(result["outils"], ["describe_table"])
        self.assertGreaterEqual(result["latence_s"], 0.0)
        method, path, body = api.call.call_args.args
        self.assertEqual((method, path), ("POST", "/api/chat/completions"))
        self.assertEqual(body["model"], "vivia-dwh")
        self.assertEqual(body["messages"][0]["content"], "Decris D_TIERS")

    def test_ask_sans_tool_calls(self) -> None:
        api = mock.Mock()
        api.call.return_value = {"choices": [{"message": {"content": None}}]}
        result = ev.ask(api, "m", "Q")
        self.assertEqual((result["reponse"], result["outils"]), ("", []))


class PhoenixTests(unittest.TestCase):
    def test_push_envoie_les_exemples(self) -> None:
        client = mock.Mock()
        ev.push(client, ev.load_questions(), "jeu")
        kwargs = client.datasets.create_dataset.call_args.kwargs
        self.assertEqual(kwargs["name"], "jeu")
        self.assertEqual(len(kwargs["examples"]), len(ev.load_questions()))

    def test_run_passe_dataset_task_et_evaluators(self) -> None:
        client, api = mock.Mock(), mock.Mock()
        ev.run(client, api, "vivia-dwh", "jeu")
        client.datasets.get_dataset.assert_called_once_with(dataset="jeu")
        kwargs = client.experiments.run_experiment.call_args.kwargs
        self.assertEqual(kwargs["evaluators"], ev.EVALUATORS)
        self.assertEqual(kwargs["experiment_name"], "vivia-dwh")
        # La task passe par `ask`, donc par le client Open WebUI mocke.
        api.call.return_value = {"choices": [{"message": {"content": "ok"}}]}
        self.assertEqual(kwargs["task"]({"question": "Q"})["reponse"], "ok")

    def test_default_model_prend_le_modele_derive(self) -> None:
        cfg = {"models": [{"id": "qwen3:8b"}, {"id": "vivia-dwh", "base_model_id": "gw.x"}]}
        self.assertEqual(ev.default_model(cfg), "vivia-dwh")
        self.assertEqual(ev.default_model({"models": [{"id": "qwen3:8b"}]}), "qwen3:8b")


if __name__ == "__main__":
    unittest.main()
