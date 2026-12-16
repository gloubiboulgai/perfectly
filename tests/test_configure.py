"""`make configure` sans appel reseau : modeles declares, skills."""

import re
import tomllib
import unittest
from pathlib import Path
from typing import cast
from unittest import mock

import httpx

from vivia import configure
from vivia.configure import OpenWebUI, connections, settings, skills
from vivia.configure.client import PUBLIC_READ


class FakeOpenWebUI:
    def __init__(self, available: list[dict], entries: dict[str, dict]) -> None:
        self.available, self.entries, self.posts = available, entries, []
        self.access: dict[str, list[dict]] = {}
        self.groups = [{"name": "dwh", "id": "g1"}, {"name": "rh", "id": "g2"}]

    def call(self, method: str, path: str) -> object:
        return {
            "/api/v1/groups/": self.groups,
            "/api/models": {"data": self.available},
            "/api/v1/tools/": [{"id": "server:mcp:vivia"}],  # outils visibles de l'admin
        }[path]

    def get(self, path: str) -> dict | None:
        return self.entries.get(path.split("id=")[1].replace("%3A", ":"))

    def try_call(self, method: str, path: str, body: dict) -> dict | None:
        if path == "/api/v1/models/model/access/update":
            self.access[body["id"]] = body["access_grants"]
            return {"access_grants": body["access_grants"]}  # droits enregistres
        self.posts.append((path.split("?")[0], body))
        return None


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

    def test_an_undeclared_base_stops_the_run(self) -> None:
        # Sans entree, la base est reservee a l'admin, et only_declared la desactiverait.
        derived = {"id": "vivia", "base_model_id": "gw.m", "name": "Vivia"}
        with self.assertRaises(SystemExit) as stop:
            configure.sync_models(cast(OpenWebUI, FakeOpenWebUI([], {})), [derived])
        self.assertIn("gw.m", str(stop.exception))

    def test_a_declared_base_missing_from_the_connections_is_reported(self) -> None:
        api = FakeOpenWebUI([{"id": "gw.vrai", "owned_by": "openai"}], {})
        models = [{"id": "gw.faux", "name": "gw.faux"},
                  {"id": "vivia", "base_model_id": "gw.faux", "name": "Vivia"}]  # fmt: skip
        with mock.patch("builtins.print") as out:
            configure.sync_models(cast(OpenWebUI, api), models)
        self.assertIn("gw.faux absent", str(out.call_args_list))
        self.assertIn("gw.vrai", str(out.call_args_list))

    def test_nothing_is_disabled_without_the_option(self) -> None:
        self.assertEqual(list(self.run_sync(False)), ["qwen3:8b"])

    def test_a_tool_id_unknown_to_open_webui_stops_the_run_before_any_write(self) -> None:
        # Open WebUI enregistre un toolIds faux sans erreur : le chat s'ouvre sans l'outil.
        api = FakeOpenWebUI([], {})
        model = {"id": "vivia", "name": "Vivia", "meta": {"toolIds": ["server:mcp:faux"]}}
        with self.assertRaises(SystemExit) as stop:
            configure.sync_models(cast(OpenWebUI, api), [model])
        self.assertIn("server:mcp:faux", str(stop.exception))
        self.assertIn("server:mcp:vivia", str(stop.exception))  # les ids valides
        self.assertEqual(api.posts, [])


class SkillsTests(unittest.TestCase):
    def test_the_folder_is_one_skill_with_its_files_attached_to_every_model(self) -> None:
        cfg = tomllib.loads(Path("vivia.toml").read_text(encoding="utf-8"))
        skill = skills.read_skill(Path(cfg["skills"][0]["path"]))
        self.assertEqual(skill["id"], "oracle-elt")
        self.assertTrue(skill["description"])
        paths = [f["path"] for f in skill["files"]]
        self.assertIn("SKILL.md", paths)
        self.assertIn("references/plsql.md", paths)
        ids = [skills.read_skill(Path(entry["path"]))["id"] for entry in cfg["skills"]]
        for model in cfg["models"]:  # le prompt vivia dit quel skill charger
            if model.get("system_prompt"):
                self.assertEqual(model["meta"]["skillIds"], ids, model["id"])
        # Chaque fichier cite par un autre existe.
        for file in skill["files"]:
            for cited in re.findall(r"`(references/[\w.-]+)`", file["content"]):
                self.assertIn(cited, paths, f"{file['path']} cite {cited}")

    def test_sync_creates_then_updates_and_sets_public_read(self) -> None:
        class Api:
            def __init__(self, current: dict | None) -> None:
                self.current, self.posts = current, []

            def get(self, path: str) -> dict | None:
                return self.current

            def try_call(self, method: str, path: str, body: dict) -> None:
                self.posts.append((path, body))

        entry = {"path": "src/openwebui/skills/oracle-elt", "public": True}
        api = Api(None)
        configure.sync_skills(cast(OpenWebUI, api), [entry])
        (create, body), (access, grants) = api.posts
        self.assertEqual(create, "/api/v1/skills/create")
        self.assertIn("references/plsql.md", [f["path"] for f in body["files"]])
        self.assertEqual(access, "/api/v1/skills/id/oracle-elt/access/update")
        self.assertEqual(grants, {"access_grants": PUBLIC_READ})

        # Existant : les fichiers sont remplaces a partir de la version lue.
        api = Api({"id": "oracle-elt", "version_id": "v1"})
        configure.sync_skills(cast(OpenWebUI, api), [entry | {"public": False}])
        (update, body), (_, grants) = api.posts
        self.assertEqual(update, "/api/v1/skills/id/oracle-elt/update")
        self.assertEqual(body["expected_version_id"], "v1")
        self.assertEqual(grants, {"access_grants": []})


if __name__ == "__main__":
    unittest.main()


class ConnectionsTests(unittest.TestCase):
    def setUp(self) -> None:
        for name, value in {"LLM_CLUSTER_URL": "https://gw/v1/", "LLM_CLUSTER_API_KEY": "",
                            "LLM_GPU_URL": "http://gpu:11434/v1"}.items():  # fmt: skip
            patch = mock.patch.object(connections.settings, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_connection_is_appended_then_updated_with_the_key_of_its_endpoint(self) -> None:
        class Api:
            def __init__(self, current: dict | None) -> None:
                self.current, self.posts = current, []

            def call(self, method: str, path: str) -> dict | None:
                return self.current

            def try_call(self, method: str, path: str, body: dict) -> None:
                self.posts.append((path, body))

        conn = {"endpoint": "cluster", "config": {"prefix_id": "gw"}}
        api = Api({"OPENAI_API_BASE_URLS": ["https://or/v1"], "OPENAI_API_KEYS": ["k0"],
                   "OPENAI_API_CONFIGS": {"0": {"enable": True}}})  # fmt: skip
        with mock.patch.object(connections.settings, "LLM_CLUSTER_API_KEY", "secret"):
            configure.sync_connections(cast(OpenWebUI, api), [conn])
            path, body = api.posts[0]
            self.assertEqual(path, "/openai/config/update")
            self.assertEqual(body["OPENAI_API_BASE_URLS"], ["https://or/v1", "https://gw/v1"])
            self.assertEqual(body["OPENAI_API_KEYS"], ["k0", "secret"])
            self.assertEqual(body["OPENAI_API_CONFIGS"]["1"], {"prefix_id": "gw"})

            api.current = body  # relance : meme URL, pas de doublon
            configure.sync_connections(cast(OpenWebUI, api), [conn])
            self.assertEqual(api.posts[1][1]["OPENAI_API_BASE_URLS"], body["OPENAI_API_BASE_URLS"])

    def test_without_a_key_in_the_settings_the_key_set_in_the_ui_is_kept(self) -> None:
        posts = []
        current = {"OPENAI_API_BASE_URLS": ["https://gw/v1"], "OPENAI_API_KEYS": ["cle-ui"],
                   "OPENAI_API_CONFIGS": {"0": {"enable": True}}}  # fmt: skip
        api = mock.Mock(call=lambda method, path: current,
                        try_call=lambda method, path, body: posts.append(body))  # fmt: skip
        configure.sync_connections(api, [{"endpoint": "cluster", "config": {"prefix_id": "gw"}}])
        self.assertEqual(posts[0]["OPENAI_API_KEYS"], ["cle-ui"])
        self.assertEqual(posts[0]["OPENAI_API_CONFIGS"]["0"], {"enable": True, "prefix_id": "gw"})

    def test_ollama_connection_goes_to_the_ollama_api_without_v1(self) -> None:
        class Api:
            def __init__(self) -> None:
                self.posts = []

            def call(self, method: str, path: str) -> dict | None:
                assert path == "/ollama/config"
                return {"OLLAMA_BASE_URLS": ["http://ollama:11434"],
                        "OLLAMA_API_CONFIGS": {"0": {"enable": True}}}  # fmt: skip

            def try_call(self, method: str, path: str, body: dict) -> None:
                self.posts.append((path, body))

        conn = {"type": "ollama", "endpoint": "gpu", "config": {"enable": True}}
        api = Api()
        configure.sync_connections(cast(OpenWebUI, api), [conn])
        ((path, body),) = api.posts
        self.assertEqual(path, "/ollama/config/update")
        self.assertEqual(body["OLLAMA_BASE_URLS"], ["http://ollama:11434", "http://gpu:11434"])
        self.assertEqual(body["OLLAMA_API_CONFIGS"]["1"], {"enable": True})

    def test_unknown_type_stops_the_run(self) -> None:
        with self.assertRaises(SystemExit):
            configure.sync_connections(mock.Mock(), [{"type": "llama", "endpoint": "gpu"}])

    def test_an_endpoint_without_url_or_a_connection_without_endpoint_stops_the_run(self) -> None:
        api = mock.Mock(call=lambda method, path: {})
        for conn in ({"endpoint": "inconnu"}, {"url": "https://gw/v1"}):
            with self.subTest(conn=conn), self.assertRaises(SystemExit):
                configure.sync_connections(api, [conn])


class GroupsTests(unittest.TestCase):
    def test_group_members_follow_the_declared_users(self) -> None:
        class Api:
            def __init__(self) -> None:
                self.posts = []

            def call(self, method: str, path: str, body: dict | None = None) -> object:
                return {
                    "/api/v1/users/all": {"users": [{"email": "a@x", "id": "ua"},
                                                        {"email": "b@x", "id": "ub"}]},
                    "/api/v1/groups/": [{"name": "dwh", "id": "g1"}],
                    "/api/v1/groups/id/g1/users": [{"id": "ub"}, {"id": "uc"}],
                }[path]  # fmt: skip

            def try_call(self, method: str, path: str, body: dict) -> None:
                self.posts.append((path, body))

        api = Api()
        users = [{"email": "a@x", "groups": ["dwh"]}, {"email": "b@x", "groups": ["dwh"]}]
        configure.sync_users(cast(OpenWebUI, api), users, [{"name": "dwh"}])
        posts = dict(api.posts)
        self.assertNotIn("user_ids", posts["/api/v1/groups/id/g1/update"])
        self.assertEqual(posts["/api/v1/groups/id/g1/users/add"], {"user_ids": ["ua"]})
        self.assertEqual(posts["/api/v1/groups/id/g1/users/remove"], {"user_ids": ["uc"]})


BASE = {"id": "gw.m", "name": "gw.m", "public": True, "meta": {"hidden": True}}


class DerivedModelTests(unittest.TestCase):
    def test_public_model_gets_read_grants_and_keeps_its_base(self) -> None:
        model = {"id": "vivia-dwh", "base_model_id": "gw.m", "name": "Vivia DWH", "public": True,
                 "meta": {"builtinTools": {"web_search": False}}, "params": {}}  # fmt: skip
        api = FakeOpenWebUI([], {})
        configure.sync_models(cast(OpenWebUI, api), [model, BASE])
        path, body = api.posts[0]
        self.assertEqual(path, "/api/v1/models/create")
        self.assertEqual(body["base_model_id"], "gw.m")
        self.assertNotIn("public", body)
        self.assertEqual(api.access["vivia-dwh"], PUBLIC_READ)

    def test_groups_read_editors_read_and_write_nothing_is_admin_only(self) -> None:
        # Droits poses par access/update a chaque passage : /update les ignore.
        api = FakeOpenWebUI([], {"m": {"id": "m"}})
        models = [{"id": "m", "name": "m", "groups": ["dwh"], "editors": ["rh", "dwh"]},
                  {"id": "n", "name": "n"}]  # fmt: skip
        configure.sync_models(cast(OpenWebUI, api), models)

        def grant(group: str, permission: str) -> dict:
            return {"principal_type": "group", "principal_id": group, "permission": permission}

        expected = [grant("g1", "read"), grant("g2", "read"), grant("g2", "write"),
                    grant("g1", "write")]  # fmt: skip
        self.assertEqual(api.access, {"m": expected, "n": []})
        self.assertNotIn("editors", api.posts[0][1])

    def test_a_minimal_entry_leaves_the_rest_to_its_editors(self) -> None:
        osiria = {"id": "o", "base_model_id": "gw.m", "name": "O", "editors": ["rh"]}
        api = FakeOpenWebUI([], {})
        configure.sync_models(cast(OpenWebUI, api), [osiria, BASE])
        self.assertEqual(api.posts[0][1]["meta"], {})  # creation : champs exiges par l'API
        # Existant : prompt et knowledge poses dans l'UI restent.
        edited = {"id": "o", "meta": {"knowledge": ["k"]}, "params": {"system": "p"}}
        api = FakeOpenWebUI([], {"o": edited})
        configure.sync_models(cast(OpenWebUI, api), [osiria, BASE])
        body = api.posts[0][1]
        self.assertEqual((body["meta"], body["params"]), (edited["meta"], edited["params"]))

    def test_a_base_less_open_than_its_derived_model_stops_the_run(self) -> None:
        derived = {"id": "vivia", "base_model_id": "gw.m", "name": "Vivia", "public": True}
        for base in ({**BASE, "public": False, "meta": {"hidden": True, "public": True}},
                     {**BASE, "public": False, "groups": ["dwh"]}):  # fmt: skip
            with self.assertRaises(SystemExit) as stop:
                configure.sync_models(cast(OpenWebUI, FakeOpenWebUI([], {})), [derived, base])
            self.assertIn("gw.m n'est pas lisible par tous les comptes", str(stop.exception))
        # Une base publique, ou ouverte aux memes groupes, convient.
        grouped = {**derived, "public": False, "groups": ["dwh"]}
        base = {**BASE, "public": False, "groups": ["dwh", "rh"]}
        configure.sync_models(cast(OpenWebUI, FakeOpenWebUI([], {})), [grouped, base])

    def test_grants_not_stored_as_asked_are_reported(self) -> None:
        api = FakeOpenWebUI([], {})
        api.try_call = lambda method, path, body: {"access_grants": []}  # Open WebUI n'a rien garde
        with mock.patch("builtins.print") as out:
            configure.sync_models(cast(OpenWebUI, api), [{"id": "m", "name": "m", "public": True}])
        self.assertIn("droits de m non appliques", str(out.call_args_list))

    def test_an_unknown_group_stops_the_run(self) -> None:
        api = FakeOpenWebUI([], {})
        with self.assertRaises(SystemExit) as stop:
            configure.sync_models(cast(OpenWebUI, api), [{"id": "m", "groups": ["dhw"]}])
        self.assertIn("dhw", str(stop.exception))
        self.assertIn("dwh", str(stop.exception))


class DeclaredModelsTests(unittest.TestCase):
    def test_each_base_is_readable_by_the_accounts_of_its_derived_models(self) -> None:
        # Open WebUI refuse un modele derive a un compte qui ne lit pas sa base.
        def readers(model: dict) -> set[str]:
            return {"*"} if model.get("public") else {*model.get("groups", []),
                                                      *model.get("editors", [])}  # fmt: skip

        cfg = tomllib.loads(Path("vivia.toml").read_text(encoding="utf-8"))
        declared = {m["id"]: m for m in cfg["models"]}
        for model in cfg["models"]:
            if base := model.get("base_model_id"):
                self.assertIn(base, declared, model["id"])
                self.assertTrue(declared[base]["meta"]["hidden"], base)
                base_readers = readers(declared[base])
                self.assertTrue("*" in base_readers or readers(model) <= base_readers, model["id"])

    def test_every_model_keeps_only_the_chosen_builtin_tools(self) -> None:
        cfg = tomllib.loads(Path("vivia.toml").read_text(encoding="utf-8"))
        chosen = {"time", "knowledge", "user_input", "skills", "subagents"}
        for model in cfg["models"]:
            tools = configure.deep_merge(cfg["model_defaults"], model)["meta"]["builtinTools"]
            enabled = {name for name, on in tools.items() if on}
            self.assertEqual(enabled, chosen, model["id"])
            self.assertEqual(len(tools), 21, model["id"])  # toutes les categories d'Open WebUI


class ToolServerTests(unittest.TestCase):
    def test_the_mcp_server_is_readable_by_every_account(self) -> None:
        # Sans access_grants, Open WebUI reserve le serveur a l'admin : les autres comptes
        # recoivent le modele sans ses outils, sans erreur.
        cfg = tomllib.loads(Path("vivia.toml").read_text(encoding="utf-8"))
        for server in cfg["api"]["configs/tool_servers"]["TOOL_SERVER_CONNECTIONS"]:
            self.assertEqual(server["config"]["access_grants"], PUBLIC_READ, server["url"])

    def test_every_model_attaches_a_declared_server(self) -> None:
        # Un id inconnu dans toolIds donne un modele sans outils, sans erreur.
        cfg = tomllib.loads(Path("vivia.toml").read_text(encoding="utf-8"))
        servers = cfg["api"]["configs/tool_servers"]["TOOL_SERVER_CONNECTIONS"]
        declared = {f"server:{s['type']}:{s['info']['id']}" for s in servers}
        for model in cfg["models"]:
            for tool_id in model.get("meta", {}).get("toolIds", []):
                self.assertIn(tool_id, declared, model["id"])


class SystemPromptTests(unittest.TestCase):
    def test_une_cle_file_envoie_le_contenu_du_fichier(self) -> None:
        cfg = tomllib.loads(Path("vivia.toml").read_text(encoding="utf-8"))
        sent = settings.read_files(cfg["api"]["configs/subagents"])
        expected = Path("src/openwebui/prompts/subagent.md").read_text(encoding="utf-8").strip()
        self.assertEqual(sent["SUBAGENTS_SYSTEM_PROMPT"], expected)
        self.assertNotIn("SUBAGENTS_SYSTEM_PROMPT_FILE", sent)
        self.assertEqual(sent["SUBAGENTS_MAX_OUTPUT"], 96000)  # le reste passe tel quel

    def test_le_markdown_declare_devient_params_system(self) -> None:
        model = {"id": "vivia-dwh", "name": "Vivia DWH", "params": {"function_calling": "native"},
                 "system_prompt": "src/openwebui/prompts/agent.md"}  # fmt: skip
        api = FakeOpenWebUI([], {})
        configure.sync_models(cast(OpenWebUI, api), [model])
        body = api.posts[0][1]
        expected = Path(model["system_prompt"]).read_text(encoding="utf-8").strip()
        self.assertEqual(body["params"], {"function_calling": "native", "system": expected})
        self.assertNotIn("system_prompt", body)  # chemin local, pas un champ de l'API

    def test_sans_prompt_declare_les_params_sont_intacts(self) -> None:
        api = FakeOpenWebUI([], {})
        model = {"id": "m", "name": "m", "params": {"function_calling": "native"}}
        configure.sync_models(cast(OpenWebUI, api), [model])
        self.assertEqual(api.posts[0][1]["params"], {"function_calling": "native"})

    def test_chaque_modele_declare_pointe_un_fichier_existant(self) -> None:
        cfg = tomllib.loads(Path("vivia.toml").read_text(encoding="utf-8"))
        paths = [m["system_prompt"] for m in cfg["models"] if m.get("system_prompt")]
        self.assertTrue(paths)
        for path in paths:
            self.assertTrue(Path(path).is_file(), path)


class ErrorOutputTests(unittest.TestCase):
    def test_a_422_never_prints_the_body_that_was_sent(self) -> None:
        from vivia.configure.client import error_detail

        sent = {"OPENAI_API_KEYS": ["sk-secret"]}
        error = {"loc": ["body", "OPENAI_API_CONFIGS"], "msg": "Field required", "input": sent}
        body = {"detail": [error]}
        res = httpx.Response(422, json=body)
        self.assertEqual(error_detail(res), "body.OPENAI_API_CONFIGS: Field required")
        self.assertEqual(error_detail(httpx.Response(403, json={"detail": "Interdit"})), "Interdit")
        self.assertEqual(error_detail(httpx.Response(502, text="Bad Gateway")), "Bad Gateway")
