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

    def test_a_model_without_a_configured_endpoint_stops_everything(self) -> None:
        for model in ["qwen3:8b", "@local", "qwen3:8b@gpu", "qwen3:8b@inconnu"]:
            with self.subTest(model), self.assertRaises(SystemExit):
                llm.target(model)


if __name__ == "__main__":
    unittest.main()
