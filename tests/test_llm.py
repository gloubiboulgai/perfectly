import unittest
from unittest import mock

import httpx

from vivia import llm


class LlmTests(unittest.TestCase):
    def setUp(self) -> None:
        for name, value in {"LLM_CLUSTER_URL": "https://gw/v1", "LLM_CLUSTER_API_KEY": "secret",
                            "LLM_GPU_URL": ""}.items():  # fmt: skip
            patch = mock.patch.object(llm.settings, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_model_is_sent_to_its_endpoint_with_its_key(self) -> None:
        requete = httpx.Request("POST", "https://gw/v1/chat/completions")
        reponse = httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]},
                                 request=requete)  # fmt: skip
        with mock.patch.object(llm.httpx, "post", return_value=reponse) as post:
            body = llm.chat("qwen3:8b@cluster", [])
        self.assertEqual(body["choices"][0]["message"]["content"], "ok")
        self.assertEqual(post.call_args.args[0], "https://gw/v1/chat/completions")
        self.assertEqual(post.call_args.kwargs["json"]["model"], "qwen3:8b")
        self.assertEqual(post.call_args.kwargs["headers"], {"Authorization": "Bearer secret"})
        # Sans cle (`local`) : aucun en-tete. Un id qui contient deja `@` (digest Ollama, Vertex) :
        # seul le dernier nomme l'endpoint.
        self.assertEqual(llm.target("m@sha256:ab@local"),
                         ("http://localhost:11434/v1", "", "m@sha256:ab"))  # fmt: skip

    def test_a_5xx_a_429_or_a_network_cut_is_retried_after_a_wait(self) -> None:
        requete = httpx.Request("POST", "https://gw/v1/chat/completions")
        ok = httpx.Response(200, json={"choices": []}, request=requete)
        reponses = [httpx.Response(500, request=requete), httpx.ConnectError("refus"),
                    httpx.Response(429, request=requete), ok]  # fmt: skip
        with (
            mock.patch.object(llm.httpx, "post", side_effect=reponses),
            mock.patch.object(llm.time, "sleep") as sleep,
        ):
            self.assertEqual(llm.chat("m@cluster", []), {"choices": []})
        self.assertEqual([c.args[0] for c in sleep.call_args_list], list(llm.WAITS))
        # Ce que `chat` retente, et que le bench compte comme un echec de la question.
        self.assertEqual([llm.transient(s) for s in (0, 429, 500, 503, 400, 404)],
                         [True, True, True, True, False, False])  # fmt: skip
        # Le dernier echec leve ; une autre 4xx (contexte depasse, modele absent) tout de suite.
        for reponses, attentes in (([httpx.Response(503, request=requete)] * 4, 3),
                                   ([httpx.Response(400, request=requete)], 0)):  # fmt: skip
            with (
                self.subTest(reponses[0].status_code),
                mock.patch.object(llm.httpx, "post", side_effect=reponses),
                mock.patch.object(llm.time, "sleep") as sleep,
                self.assertRaises(httpx.HTTPStatusError),
            ):
                llm.chat("m@cluster", [])
            self.assertEqual(sleep.call_count, attentes)

    def test_a_deadline_bounds_each_attempt_and_stops_retrying_in_time(self) -> None:
        requete = httpx.Request("POST", "https://gw/v1/chat/completions")
        horloge, delais = [100.0], []

        def lent(*_: object, timeout: float, **__: object) -> httpx.Response:
            delais.append(timeout)
            horloge[0] += 20
            return httpx.Response(503, request=requete)

        with (
            mock.patch.object(llm.httpx, "post", side_effect=lent) as post,
            mock.patch.object(llm.time, "monotonic", side_effect=lambda: horloge[0]),
            mock.patch.object(llm.time, "sleep", side_effect=lambda s: horloge.append(s)),
        ):
            with self.assertRaises(TimeoutError):
                llm.chat("m@cluster", [], deadline=50.0)  # deja passee : aucun appel
            self.assertEqual(post.call_count, 0)
            # Chaque essai n'attend que le temps qui reste (35 s, puis 15 s) ; apres le second,
            # l'attente de 30 s depasserait l'echeance : TimeoutError, sans attendre.
            with self.assertRaises(TimeoutError):
                llm.chat("m@cluster", [], deadline=135.0)
        self.assertEqual(delais, [35.0, 15.0])
        self.assertEqual(horloge[1:], [5])

    def test_each_attempt_is_logged_with_the_server_response(self) -> None:
        requete = httpx.Request("POST", "https://gw/v1/chat/completions")
        reponses = [httpx.Response(503, text="no healthy upstream", request=requete),
                    httpx.Response(200, json={"choices": [], "usage": {"total_tokens": 7}},
                                   request=requete)]  # fmt: skip
        with (
            mock.patch.object(llm.httpx, "post", side_effect=reponses),
            mock.patch.object(llm.time, "sleep"),
            self.assertLogs(llm.log, "DEBUG") as logs,
        ):
            llm.chat("m@cluster", [{"role": "user", "content": "Q"}])
        envoi, echec, succes = (vars(record) for record in logs.records)
        self.assertEqual((envoi["url"], envoi["messages"]), ("https://gw/v1", 1))
        self.assertGreater(envoi["taille"], 0)
        # La reponse du serveur dit d'ou vient la 503 ; la taille de la requete, si elle y est
        # pour quelque chose.
        self.assertEqual((echec["statut"], echec["tentative"], echec["attente_s"]), (503, 1, 5))
        self.assertEqual(
            (echec["reponse"], echec["taille"]), ("no healthy upstream", envoi["taille"])
        )
        self.assertEqual((succes["statut"], succes["tentative"]), (200, 2))
        self.assertEqual(succes["usage"], {"total_tokens": 7})
        self.assertNotIn("secret", str([vars(record) for record in logs.records]))

    def test_a_model_without_a_configured_endpoint_stops_everything(self) -> None:
        for model in ["qwen3:8b", "@local", "qwen3:8b@gpu", "qwen3:8b@inconnu"]:
            with self.subTest(model), self.assertRaises(SystemExit):
                llm.target(model)


if __name__ == "__main__":
    unittest.main()
