"""`make configure` sans appel reseau : modeles declares, skills."""

import re
import tomllib
import unittest
from pathlib import Path
from typing import cast
from unittest import mock

from vivia import configure
from vivia.configure import OpenWebUI, connections, skills


class FakeOpenWebUI:
    def __init__(self, available: list[dict], entries: dict[str, dict]) -> None:
        self.available, self.entries, self.posts = available, entries, []

    def get(self, path: str) -> dict | None:
        if path == "/api/models":
            return {"data": self.available}
        return self.entries.get(path.split("id=")[1].replace("%3A", ":"))

    def try_call(self, method: str, path: str, body: dict) -> None:
        self.posts.append((path.split("?")[0], body))


class OnlyDeclaredModelsTests(unittest.TestCase):
    declared = [{"id": "qwen3:8b", "name": "qwen3:8b", "is_active": True}]  # noqa: RUF012

    def run_sync(
        self, only_declared: bool, entries: dict | None = None
    ) -> dict[str, tuple[str, dict]]:
        api = FakeOpenWebUI(
            [
                {"id": "qwen3:8b", "owned_by": "ollama"},
                {"id": "nomic-embed-text:latest", "name": "nomic", "owned_by": "ollama"},
                {"id": "mon-assistant", "owned_by": "ollama"},
                {"id": "arena-model", "owned_by": "arena"},
            ],
            entries or {},
        )
        configure.sync_models(cast(OpenWebUI, api), self.declared, only_declared)
        return {body["id"]: (path, body) for path, body in api.posts}

    def test_every_other_model_gets_an_inactive_entry(self) -> None:
        posts = self.run_sync(
            True, {"mon-assistant": {"id": "mon-assistant", "base_model_id": "x"}}
        )
        self.assertTrue(posts["qwen3:8b"][1]["is_active"])
        # Modele Ollama sans entree : creee, desactivee, avec les champs exiges par l'API.
        path, body = posts["nomic-embed-text:latest"]
        self.assertEqual(path, "/api/v1/models/create")
        self.assertEqual(body, {"id": "nomic-embed-text:latest", "name": "nomic", "meta": {},
                                "params": {}, "is_active": False})  # fmt: skip
        # Modele du workspace : son entree est conservee, seul is_active change.
        path, body = posts["mon-assistant"]
        self.assertEqual(path, "/api/v1/models/model/update")
        self.assertEqual(body, {"id": "mon-assistant", "base_model_id": "x", "is_active": False})
        self.assertNotIn("arena-model", posts)

    def test_base_model_is_reactivated_and_kept_active(self) -> None:
        derived = {"id": "vivia", "base_model_id": "gw.m", "name": "Vivia"}
        api = FakeOpenWebUI(
            [{"id": "gw.m", "owned_by": "openai"}],
            {"gw.m": {"id": "gw.m", "is_active": False}},  # desactive par un configure passe
        )
        configure.sync_models(cast(OpenWebUI, api), [derived], only_declared=True)
        self.assertEqual(api.posts[0][1], {"id": "gw.m", "is_active": True})
        self.assertNotIn({"id": "gw.m", "is_active": False}, [b for _, b in api.posts])

    def test_unknown_base_model_is_reported(self) -> None:
        api = FakeOpenWebUI([{"id": "gw.vrai", "owned_by": "openai"}], {})
        derived = {"id": "vivia", "base_model_id": "gw.faux", "name": "Vivia"}
        with mock.patch("builtins.print") as out:
            configure.sync_models(cast(OpenWebUI, api), [derived])
        self.assertIn("gw.faux absent", str(out.call_args_list))
        self.assertIn("gw.vrai", str(out.call_args_list))

    def test_nothing_is_disabled_without_the_option(self) -> None:
        self.assertEqual(list(self.run_sync(False)), ["qwen3:8b"])


class SkillsTests(unittest.TestCase):
    def test_every_markdown_file_is_a_skill_attached_to_the_model(self) -> None:
        cfg = tomllib.loads(Path("vivia.toml").read_text())
        files = [f for entry in cfg["skills"] for f in skills.skill_files(Path(entry["path"]))]
        declared = [skills.read_skill(f) for f in files]
        ids = [s["id"] for s in declared]
        self.assertEqual(ids[0], "oracle-elt")
        self.assertIn("dwh", ids)
        for skill in declared:
            self.assertTrue(skill["description"] and not skill["content"].startswith("---"))
        self.assertEqual(sorted(ids), sorted(cfg["models"][0]["meta"]["skillIds"]))
        # Chaque skill cite par un autre existe.
        for skill in declared:
            for cited in re.findall(r"`(oracle-elt[\w-]*)`", skill["content"]):
                self.assertIn(cited, ids, f"{skill['id']} cite {cited}")

    def test_sync_creates_then_updates_with_public_read(self) -> None:
        class Api:
            def __init__(self, known: set[str]) -> None:
                self.known, self.posts = known, []

            def get(self, path: str) -> dict | None:
                return {} if path.rsplit("/", 1)[1] in self.known else None

            def try_call(self, method: str, path: str, body: dict) -> None:
                self.posts.append((path, body))

        api = Api({"oracle-elt"})
        configure.sync_skills(
            cast(OpenWebUI, api), [{"path": "src/openwebui/skills/oracle-elt", "public": True}]
        )
        self.assertEqual(api.posts[0][0], "/api/v1/skills/id/oracle-elt/update")
        self.assertTrue(all(p == "/api/v1/skills/create" for p, _ in api.posts[1:]))
        self.assertEqual(api.posts[0][1]["access_grants"][0]["principal_id"], "*")


if __name__ == "__main__":
    unittest.main()


class ConnectionsTests(unittest.TestCase):
    def test_connection_is_appended_then_updated_with_the_key_from_the_environment(self) -> None:
        class Api:
            def __init__(self, current: dict | None) -> None:
                self.current, self.posts = current, []

            def get(self, path: str) -> dict | None:
                return self.current

            def try_call(self, method: str, path: str, body: dict) -> None:
                self.posts.append((path, body))

        conn = {
            "url": "https://gw/v1/",
            "api_key_env": "LLM_GATEWAY_API_KEY",
            "config": {"prefix_id": "gw"},
        }
        api = Api({"OPENAI_API_BASE_URLS": ["https://or/v1"], "OPENAI_API_KEYS": ["k0"],
                   "OPENAI_API_CONFIGS": {"0": {"enable": True}}})  # fmt: skip
        with mock.patch.object(connections.settings, "llm_gateway_api_key", "secret"):
            configure.sync_connections(cast(OpenWebUI, api), [conn])
            path, body = api.posts[0]
            self.assertEqual(path, "/openai/config/update")
            self.assertEqual(body["OPENAI_API_BASE_URLS"], ["https://or/v1", "https://gw/v1"])
            self.assertEqual(body["OPENAI_API_KEYS"], ["k0", "secret"])
            self.assertEqual(body["OPENAI_API_CONFIGS"]["1"], {"prefix_id": "gw"})

            api.current = body  # relance : meme URL, pas de doublon
            configure.sync_connections(cast(OpenWebUI, api), [conn])
            self.assertEqual(api.posts[1][1]["OPENAI_API_BASE_URLS"], body["OPENAI_API_BASE_URLS"])

    def test_missing_key_stops_the_run(self) -> None:
        conn = {"url": "https://gw/v1", "api_key_env": "ABSENT_KEY"}
        with self.assertRaises(SystemExit):
            configure.sync_connections(mock.Mock(get=lambda path: {}), [conn])


class DerivedModelTests(unittest.TestCase):
    def test_public_model_gets_read_grants_and_keeps_its_base(self) -> None:
        model = {"id": "vivia-dwh", "base_model_id": "gw.m", "name": "Vivia DWH", "public": True,
                 "meta": {"builtinTools": {"web_search": False}}, "params": {}}  # fmt: skip
        api = FakeOpenWebUI([], {})
        configure.sync_models(cast(OpenWebUI, api), [model])
        path, body = api.posts[0]
        self.assertEqual(path, "/api/v1/models/create")
        self.assertEqual(body["base_model_id"], "gw.m")
        self.assertEqual(body["access_grants"], skills.PUBLIC_READ)
        self.assertNotIn("public", body)


class SystemPromptTests(unittest.TestCase):
    def test_le_markdown_declare_devient_params_system(self) -> None:
        model = {"id": "vivia-dwh", "name": "Vivia DWH", "params": {"function_calling": "native"},
                 "system_prompt": "src/openwebui/prompts/vivia-dwh.md"}  # fmt: skip
        api = FakeOpenWebUI([], {})
        configure.sync_models(cast(OpenWebUI, api), [model])
        body = api.posts[0][1]
        expected = Path(model["system_prompt"]).read_text().strip()
        self.assertEqual(body["params"], {"function_calling": "native", "system": expected})
        self.assertNotIn("system_prompt", body)  # chemin local, pas un champ de l'API

    def test_sans_prompt_declare_les_params_sont_intacts(self) -> None:
        api = FakeOpenWebUI([], {})
        model = {"id": "m", "name": "m", "params": {"function_calling": "native"}}
        configure.sync_models(cast(OpenWebUI, api), [model])
        self.assertEqual(api.posts[0][1]["params"], {"function_calling": "native"})

    def test_chaque_modele_declare_pointe_un_fichier_existant(self) -> None:
        cfg = tomllib.loads(Path("vivia.toml").read_text())
        paths = [m["system_prompt"] for m in cfg["models"] if m.get("system_prompt")]
        self.assertTrue(paths)
        for path in paths:
            self.assertTrue(Path(path).is_file(), path)
