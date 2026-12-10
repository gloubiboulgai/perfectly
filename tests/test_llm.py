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

    def test_a_model_without_a_configured_endpoint_stops_everything(self) -> None:
        for model in ["qwen3:8b", "@local", "qwen3:8b@gpu", "qwen3:8b@inconnu"]:
            with self.subTest(model), self.assertRaises(SystemExit):
                llm.target(model)


if __name__ == "__main__":
    unittest.main()
