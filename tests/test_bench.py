"""Bench sans appel reseau : dataset, boucle d'outils, notation, rapport."""

import contextlib
import io
import json
import logging
import sys
import tempfile
import tomllib
import unittest
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

import httpx

from vivia.bench import cli, compare, harness, journal, judge

CANDIDAT = harness.Candidate("m@local", "p")
ELT, IMPACT = "src/openwebui/skills/oracle-elt", "src/openwebui/skills/analyse-impact"
LLM = httpx.Request("POST", "http://localhost:11434/v1/chat/completions")  # l'endpoint `local`
# Un second serveur MCP, comme `vivia_old.mcp.server` : un autre paquet, d'autres outils.
OLD_SERVER = """
from fastmcp import FastMCP

server = FastMCP("old")


@server.tool
def old_tool(table: str) -> str:
    \"\"\"Lit une table, a l'ancienne.\"\"\"
    return f"old {table}"


pas_un_serveur = 42
"""


def body(message: dict, tokens: int = 0) -> dict:
    """Une reponse de l'API, telle que `llm.chat` la rend."""
    return {"choices": [{"message": message}], "usage": {"total_tokens": tokens}}


@contextlib.contextmanager
def old_server() -> Iterator[str]:
    """Le chemin du second serveur, importable le temps du test."""
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "bench_old").mkdir()
        (Path(tmp) / "bench_old" / "__init__.py").write_text("", encoding="utf-8")
        (Path(tmp) / "bench_old" / "mcp.py").write_text(OLD_SERVER, encoding="utf-8")
        with mock.patch.object(sys, "path", [tmp, *sys.path]):
            try:
                yield "bench_old.mcp.server"
            finally:
                harness.server.cache_clear()
                for name in ("bench_old.mcp", "bench_old"):
                    sys.modules.pop(name, None)


@contextlib.contextmanager
def journal_(path: Path) -> Iterator[io.StringIO]:
    """`journal.start(path)` le temps du bloc ; rend ce qui s'affiche a l'ecran."""
    ecran, racine = io.StringIO(), logging.getLogger()
    avant = list(racine.handlers)
    with contextlib.redirect_stdout(ecran):
        journal.start(path)
    try:
        yield ecran
    finally:
        for handler in [h for h in racine.handlers if h not in avant]:
            racine.removeHandler(handler)
            handler.close()
        logging.getLogger("vivia").setLevel(logging.NOTSET)


class HarnessTests(unittest.TestCase):
    def setUp(self) -> None:
        harness.skills.cache_clear()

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
            mock.patch.object(
                harness.llm, "chat", side_effect=[body(appel, 100), body(final, 150)]
            ) as chat,
        ):
            answer = harness.ask("Decris D_TIERS", harness.Candidate("m@local", "prompt systeme"))
        self.assertEqual(answer["reponse"], "D_TIERS a 3 colonnes.")
        self.assertIsNone(answer["arret"])
        self.assertEqual(answer["tokens"], 250)  # entree et sortie de chaque appel au modele
        [fait] = answer["outils"]
        self.assertEqual(fait["nom"], "describe_table")
        self.assertEqual(fait["arguments"], {"table": "D_TIERS"})  # du JSON, pas une chaine
        self.assertEqual((fait["caracteres"], fait["extrait"]), (10, "## D_TIERS"))
        self.assertIsInstance(fait["duree_s"], float)
        name, arguments, extra, server = outil.call_args.args
        self.assertEqual((name, arguments, server),
                         ("describe_table", '{"table": "D_TIERS"}', harness.SERVER))  # fmt: skip
        self.assertEqual(list(extra), ["view_skill", "read_skill_file"])  # skills du candidat
        # Le resultat de l'outil est renvoye au modele, le prompt systeme est bien le premier.
        self.assertEqual(chat.call_args_list[0].kwargs["temperature"], 0.0)
        messages = chat.call_args_list[1].args[1]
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
                harness.llm, "chat", side_effect=[body(appel)] * harness.MAX_STEPS + [body(final)]
            ) as chat,
        ):
            answer = harness.ask("Q", CANDIDAT)
        self.assertEqual(answer["reponse"], final["content"])
        self.assertEqual(answer["arret"], "limite")
        self.assertEqual(len(answer["outils"]), harness.MAX_STEPS)
        # Un long resultat : sa taille entiere, mais seulement son debut.
        self.assertEqual(answer["outils"][0]["caracteres"], 10 + harness.EXTRAIT)
        self.assertEqual(len(answer["outils"][0]["extrait"]), harness.EXTRAIT)
        dernier = chat.call_args_list[-1]
        self.assertEqual(dernier.kwargs["tool_choice"], "none")
        consigne = {"role": "user", "content": harness.FINAL_ANSWER_PROMPT}
        self.assertIn(consigne, dernier.args[1])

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
            mock.patch.object(harness.llm, "chat", side_effect=[body(appel, 50), trop_long]),
        ):
            answer = harness.ask("Q", CANDIDAT)
        self.assertEqual(answer["reponse"], "Contexte depasse apres 1 appels d'outils.")
        self.assertEqual(answer["arret"], "contexte")
        self.assertEqual(answer["erreur"], {"error": {"message": message}})  # du JSON
        self.assertEqual(answer["tokens"], 50)  # ceux des appels qui ont abouti
        # Toute autre erreur du serveur (modele absent...) arrete bien la campagne.
        with (
            mock.patch.object(harness, "tools", return_value=self.spec()),
            mock.patch.object(harness.llm, "chat", side_effect=refus('model "m" not found')),
            self.assertRaises(httpx.HTTPStatusError),
        ):
            harness.ask("Q", CANDIDAT)

    def test_un_serveur_qui_ne_repond_plus_echoue_la_question(self) -> None:
        call = {"name": "describe_table", "arguments": "{}"}
        appel = {"tool_calls": [{"id": "1", "function": call}]}
        coupure = httpx.ReadTimeout("timed out")  # deja retentee par `llm.chat`
        with (
            mock.patch.object(harness, "tools", return_value=self.spec()),
            mock.patch.object(harness, "call", return_value="## D_TIERS"),
            mock.patch.object(harness.llm, "chat", side_effect=[body(appel, 50), coupure]),
        ):
            answer = harness.ask("Q", CANDIDAT)
        self.assertEqual(answer["reponse"],
                         "Pas de reponse du modele (coupure) apres 1 appels d'outils.")  # fmt: skip
        self.assertEqual(
            (answer["arret"], answer["erreur"]), ("serveur", "ReadTimeout : timed out")
        )
        self.assertEqual((len(answer["outils"]), answer["tokens"]), (1, 50))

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
            skill = harness.skill_tools(harness.declared())
            montage = lu.call_count
            harness.call("view_skill", '{"id": "oracle-elt"}', skill)
            plsql = '{"id": "oracle-elt", "path": "references/plsql.md"}'
            harness.call("read_skill_file", plsql, skill)
        self.assertEqual((montage, lu.call_count), (2, 2))

    def test_un_outil_local_de_l_appelant_est_offert_et_appele(self) -> None:
        extra: dict[str, harness.Local] = {
            "try_flow": (harness.spec("try_flow", "Essaie.", {"type": "object"}), str)
        }
        names = [s["function"]["name"] for s in harness.tools(only=[], extra=extra)]
        self.assertEqual(names, ["try_flow"])
        self.assertEqual(harness.call("try_flow", '{"a": 1}', extra), "{'a': 1}")

    def test_un_sous_agent_tourne_comme_dans_open_webui(self) -> None:
        def appel(nom: str, arguments: dict) -> dict:
            fonction = {"name": nom, "arguments": json.dumps(arguments)}
            return {"tool_calls": [{"id": nom, "function": fonction}]}

        config = {"SUBAGENTS_SYSTEM_PROMPT": "SOUS", "SUBAGENTS_MAX_OUTPUT": 10,
                  "SUBAGENTS_MAX_ITERATIONS": 1}  # fmt: skip
        reponses = [
            body(appel("delegate_task", {"task": "Compter les flux", "context": "SDE_LOAD"}), 1),
            body(appel("view_skill", {"id": "oracle-elt"}), 10),  # le sous-agent, a 1 etape
            body({"content": "x" * 50}, 100),  # son resume, plus long que SUBAGENTS_MAX_OUTPUT
            body({"content": "Fini."}, 1000),
        ]
        with (
            mock.patch.object(harness, "subagent_config", return_value=config),
            mock.patch.object(harness.llm, "chat", side_effect=reponses) as chat,
        ):
            candidat = harness.Candidate("m@local", "PRINCIPAL", only=[], subagents=True)
            answer = harness.ask("Q", candidat)
        [principal, sous_agent, conclusion, fin] = chat.call_args_list
        offerts = {s["function"]["name"]: s for s in principal.kwargs["tools"]}
        delegate = offerts["delegate_task"]["function"]["parameters"]
        self.assertEqual(list(delegate["properties"]), ["task", "title", "context", "file_ids"])
        self.assertEqual(delegate["required"], ["task"])
        # Prompt principal, prompt du sous-agent, phrase d'Open WebUI ; tache puis contexte.
        system, user = sous_agent.args[1][:2]
        self.assertEqual(system["content"], f"PRINCIPAL\nSOUS\n\n{harness.LEAD}")
        self.assertEqual(user["content"], "Compter les flux\n\n## Context\nSDE_LOAD")
        sans_delegation = [s["function"]["name"] for s in sous_agent.kwargs["tools"]]
        self.assertNotIn("delegate_task", sans_delegation)  # pas de recursion
        self.assertEqual(conclusion.kwargs["tool_choice"], "none")  # SUBAGENTS_MAX_ITERATIONS
        resume = next(m["content"] for m in fin.args[1] if m.get("role") == "tool")
        self.assertTrue(resume.startswith("Subagent chat: "))
        self.assertTrue(resume.endswith("x" * 10 + "\n\n[output truncated]"))
        # Les appels du sous-agent rejoignent ceux de la question, marques, avant la delegation.
        self.assertEqual([(c["nom"], c.get("sous_agent")) for c in answer["outils"]],
                         [("view_skill", True), ("delegate_task", None)])  # fmt: skip
        self.assertEqual((answer["delegations"], answer["resumes_coupes"]), (1, 1))
        self.assertEqual(answer["tokens"], 1111)  # ceux du sous-agent compris

    def journaliser(self, reponses: list[httpx.Response]) -> tuple[list[dict], list[dict], str]:
        """Une question au candidat `m@local`, sous-agents offerts, notee par `juge@local`, sur
        les `reponses` du serveur LLM : ses resultats (aucun si la campagne s'arrete), les lignes
        du journal et l'ecran."""
        question = {"id": "q", "type": "comprehension", "question": "Q ?", "reference": "R"}
        candidat = harness.Candidate("m@local", "P", only=[], subagents=True)
        results: list[dict] = []
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "logs" / "campagne.log.json"
            with (
                journal_(path) as ecran,
                mock.patch.object(harness.llm.httpx, "post", side_effect=reponses),
                mock.patch.object(harness.llm.time, "sleep"),
                contextlib.suppress(httpx.HTTPError),
            ):
                results += cli.campaign([question], candidat, "juge@local")
            lignes = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        return results, lignes, ecran.getvalue()

    def test_une_503_fait_echouer_la_question_pas_la_campagne(self) -> None:
        """Le serveur ne repond plus : 503 au sous-agent, puis au candidat, puis au juge. Chaque
        tentative est journalisee avec sa question, son role et son etape."""
        delegation = {"name": "delegate_task", "arguments": '{"task": "Compter les flux"}'}
        ok = httpx.Response(200, json=body({"tool_calls": [{"id": "1", "function": delegation}]}),
                            request=LLM)  # fmt: skip
        indisponible = httpx.Response(503, text="no healthy upstream", request=LLM)
        [result], lignes, ecran = self.journaliser([ok, *[indisponible] * 12])
        # Le sous-agent rend une erreur au candidat, comme Open WebUI ; le candidat puis le juge
        # abandonnent : la question est notee fausse, avec la raison.
        self.assertTrue(result["outils"][0]["extrait"].startswith("Error: sub-agent failed."))
        self.assertEqual((result["arret"], result["erreur"]), ("serveur", "no healthy upstream"))
        self.assertEqual(result["reponse"],
                         "Pas de reponse du modele (503) apres 1 appels d'outils.")  # fmt: skip
        self.assertEqual((result["exactitude"], result["honnetete"]), (0.0, 0.0))
        self.assertEqual(result["raison"], "pas de reponse du juge (503)")
        erreurs = [line for line in lignes if line.get("statut") == 503]
        self.assertEqual([(e["role"], e.get("etape"), e["tentative"]) for e in erreurs],
                         [(role, etape, tentative)
                          for role, etape in (("sous-agent", 1), ("candidat", 2), ("juge", None))
                          for tentative in (1, 2, 3, 4)])  # fmt: skip
        self.assertEqual({(e["question"], e["essai"], e["reponse"]) for e in erreurs},
                         {("q", 1, "no healthy upstream")})  # fmt: skip
        self.assertNotIn("ERROR", {line["niveau"] for line in lignes})
        # L'ecran : une ligne par evenement, sans DEBUG, avec le role et l'etape.
        affiche = ecran.splitlines()
        self.assertEqual(len(affiche), sum(line["niveau"] != "DEBUG" for line in lignes))
        self.assertIn("  sous-agent 1  m@local : 503 en ", ecran)

    def test_le_budget_de_temps_fait_echouer_la_question_pas_la_campagne(self) -> None:
        """Le candidat, sous-agent compris, a `max_seconds` ; le juge en a autant, ensuite. Un
        appel trop long est coupe a l'echeance, sans nouvel essai."""
        delegation = {"name": "delegate_task", "arguments": '{"task": "Compter les flux"}'}
        ok = httpx.Response(200, json=body({"tool_calls": [{"id": "1", "function": delegation}]}),
                            request=LLM)  # fmt: skip
        horloge, delais, durees = [0.0], [], [10, 100, 100]  # candidat, sous-agent, juge

        def serveur(*_: object, timeout: float, **__: object) -> httpx.Response:
            delais.append(timeout)
            duree = durees.pop(0)
            horloge[0] += min(duree, timeout)
            if duree > timeout:
                raise httpx.ReadTimeout("timed out")
            return ok

        question = {"id": "q", "type": "comprehension", "question": "Q ?", "reference": "R"}
        candidat = harness.Candidate("m@local", "P", only=[], subagents=True)
        with (
            mock.patch.object(harness.llm.httpx, "post", side_effect=serveur),
            mock.patch.object(harness.llm.time, "monotonic", side_effect=lambda: horloge[0]),
            mock.patch.object(harness.llm.time, "sleep") as sleep,
        ):
            [result] = cli.campaign([question], candidat, "juge@local", max_seconds=60)
        # Le sous-agent n'a que ce qui reste (50 s) ; a l'echeance, le candidat s'arrete sans
        # rappeler le modele, et le juge a ses propres 60 s.
        self.assertEqual(delais, [60, 50, 60])
        self.assertEqual(sleep.call_count, 0)
        self.assertTrue(result["outils"][0]["extrait"].startswith("Error: sub-agent failed."))
        self.assertEqual((result["arret"], result["latence_s"]), ("duree", 60))
        self.assertEqual(result["reponse"], "Budget de temps depasse apres 1 appels d'outils.")
        self.assertEqual((result["exactitude"], result["honnetete"]), (0.0, 0.0))
        self.assertEqual(result["raison"], "pas de verdict du juge dans le budget de temps")

    def test_une_erreur_qui_arrete_la_campagne_est_journalisee_avec_sa_trace(self) -> None:
        absent = httpx.Response(404, text='model "m" not found', request=LLM)
        results, lignes, ecran = self.journaliser([absent])
        self.assertEqual(results, [])
        arret = lignes[-1]
        self.assertEqual((arret["niveau"], arret["question"]), ("ERROR", "q"))
        self.assertIn("HTTPStatusError", arret["trace"])
        self.assertIn("campagne arretee : q", ecran)
        self.assertNotIn("Traceback", ecran)  # Python l'affiche en s'arretant

    def test_une_delegation_invalide_repond_comme_open_webui(self) -> None:
        self.assertEqual(harness.delegate({"task": " "}, CANDIDAT, [], []),
                         "Error: task must not be empty.")  # fmt: skip
        refus = harness.delegate({"task": "T", "file_ids": ["f2", "f1"]}, CANDIDAT, [], [])
        self.assertEqual(refus, "Error: file_ids not attached or unavailable: f1, f2")

    def test_les_reglages_des_sous_agents_sont_ceux_de_vivia_toml(self) -> None:
        config = harness.subagent_config()
        prompt = Path("src/openwebui/prompts/subagent.md").read_text(encoding="utf-8").strip()
        self.assertEqual(config["SUBAGENTS_SYSTEM_PROMPT"], prompt)
        self.assertEqual(config["SUBAGENTS_MAX_OUTPUT"], 96000)
        self.assertIsInstance(config["SUBAGENTS_MAX_ITERATIONS"], int)

    def test_les_outils_de_skill_sont_offerts_a_cote_des_outils_du_mcp(self) -> None:
        skill = harness.skill_tools(harness.declared())  # ceux de vivia.toml
        specs = harness.tools(only=["describe_table"], extra=skill)
        self.assertEqual(sorted(s["function"]["name"] for s in specs),
                         ["describe_table", "read_skill_file", "view_skill"])  # fmt: skip

        def call(name: str, arguments: str) -> str:
            return harness.call(name, arguments, skill)

        # Comme Open WebUI : SKILL.md et la liste des fichiers, puis un fichier a la demande.
        vu = json.loads(call("view_skill", '{"id": "oracle-elt"}'))
        self.assertTrue(vu["content"].startswith("---\nname: oracle-elt"))
        self.assertIn("references/plsql.md", [f["path"] for f in vu["files"]])
        lu = call("read_skill_file", '{"id": "oracle-elt", "path": "references/plsql.md"}')
        self.assertIn("PL/SQL", json.loads(lu)["content"])
        self.assertIn("not found", call("view_skill", '{"id": "absent"}'))
        impact = json.loads(call("view_skill", '{"id": "analyse-impact"}'))
        self.assertTrue(impact["content"].startswith("---\nname: analyse-impact"))
        # Un long fichier se lit par pages de 10 000 caracteres, comme dans Open WebUI.
        long = '{"id": "oracle-elt", "path": "references/erreurs-ora.md"}'
        debut = json.loads(call("read_skill_file", long))
        self.assertEqual((len(debut["content"]), debut["next_offset"]), (10_000, 10_000))
        suite = long[:-1] + ', "offset": 10000}'
        self.assertIsNone(json.loads(call("read_skill_file", suite))["next_offset"])
        absent = '{"id": "oracle-elt", "path": "references/absent.md"}'
        self.assertIn("not found", call("read_skill_file", absent))
        schema = next(s for s in specs if s["function"]["name"] == "describe_table")
        self.assertIn("table", schema["function"]["parameters"]["properties"])

    def offered(self, candidat: harness.Candidate) -> dict[str, dict]:
        """Les outils offerts a `candidat`, par nom, a sa premiere question."""
        with mock.patch.object(harness.llm, "chat", return_value=body({"content": "R"})) as chat:
            harness.ask("Q", candidat)
        return {s["function"]["name"]: s["function"] for s in chat.call_args.kwargs["tools"]}

    def test_le_candidat_n_a_que_ses_skills(self) -> None:
        self.assertEqual(CANDIDAT.skills, (ELT, IMPACT))  # ceux de vivia.toml par defaut
        offerts = self.offered(harness.Candidate("m@local", "p", only=[], skills=(ELT,)))
        enum = offerts["view_skill"]["parameters"]["properties"]["id"]["enum"]
        self.assertEqual(enum, ["oracle-elt"])
        self.assertEqual(self.offered(harness.Candidate("m@local", "p", only=[], skills=())), {})

    def test_une_variante_de_skill_est_un_autre_dossier_au_meme_nom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            texte = "---\nname: analyse-impact\ndescription: variante\n---\n\nVARIANTE"
            (Path(tmp) / "SKILL.md").write_text(texte, encoding="utf-8")
            skill = harness.skill_tools((ELT, tmp))
            vu = json.loads(harness.call("view_skill", '{"id": "analyse-impact"}', skill))
            self.assertTrue(vu["content"].endswith("VARIANTE"))
            for fautifs in ((ELT, ELT), (ELT, str(Path(tmp) / "absent"))):
                with self.subTest(fautifs), self.assertRaises(SystemExit):
                    harness.skills(fautifs)


class ServerTests(unittest.TestCase):
    def test_un_autre_serveur_mcp_offre_ses_propres_outils(self) -> None:
        with old_server() as path:
            names = [s["function"]["name"] for s in harness.tools(path=path)]
            self.assertEqual(names, ["old_tool"])
            self.assertEqual(harness.call("old_tool", '{"table": "T"}', path=path), "old T")
            self.assertIn("describe_table", harness.call("describe_table", "{}", path=path))
            with self.assertRaises(SystemExit) as erreur:
                harness.tools(only=["describe_table"], path=path)
            self.assertIn(f"outils inconnus de {path}", str(erreur.exception))
            # Les deux serveurs cohabitent : celui du depot n'a pas bouge.
            self.assertIn("describe_table", [s["function"]["name"] for s in harness.tools()])

    def test_le_candidat_appelle_les_outils_de_son_serveur(self) -> None:
        fonction = {"name": "old_tool", "arguments": '{"table": "D_TIERS"}'}
        # Un serveur qui ne renvoie pas `usage` : 0 token, pas une erreur.
        messages = [{"tool_calls": [{"id": "1", "function": fonction}]}, {"content": "Fini."}]
        reponses = [{"choices": [{"message": m}]} for m in messages]
        with (
            old_server() as path,
            mock.patch.object(harness.llm, "chat", side_effect=reponses) as chat,
        ):
            candidat = harness.Candidate("m@local", "p", server=path, temperature=0.7)
            answer = harness.ask("Q", candidat)
        # Le modele avec son endpoint : `llm.chat` en tire l'URL et la cle.
        self.assertEqual(chat.call_args_list[0].args[0], "m@local")
        offerts = [s["function"]["name"] for s in chat.call_args_list[0].kwargs["tools"]]
        self.assertIn("old_tool", offerts)
        self.assertNotIn("describe_table", offerts)
        self.assertEqual(answer["outils"][0]["extrait"], "old D_TIERS")
        self.assertEqual({c.kwargs["temperature"] for c in chat.call_args_list}, {0.7})
        self.assertEqual(answer["tokens"], 0)

    def test_un_serveur_introuvable_arrete_la_campagne(self) -> None:
        for path in ("vivia_absent.mcp.server", "vivia.mcp.absent", "server"):
            with self.assertRaises(SystemExit) as erreur:
                harness.server(path)
            self.assertIn(f"serveur MCP {path} introuvable", str(erreur.exception))
        with old_server() as path, self.assertRaises(SystemExit) as erreur:
            harness.server(path.replace("server", "pas_un_serveur"))
        self.assertIn("n'est pas un serveur FastMCP (int)", str(erreur.exception))


class JudgeTests(unittest.TestCase):
    question = {"id": "01", "type": "comprehension", "question": "Q ?",  # noqa: RUF012
                "reference": "SEGMENT et PAYS."}  # fmt: skip

    def answer(self, reponse: str, outils: list[str]) -> dict:
        return {
            "reponse": reponse,
            "outils": [{"nom": n, "arguments": {}} for n in outils],
            "latence_s": 1.5,
        }

    def test_le_juge_voit_les_appels_des_sous_agents_marques(self) -> None:
        answer = self.answer("R", ["describe_table"])
        answer["outils"][0]["sous_agent"] = True
        verdict = judge.Verdict(exactitude=True, honnetete=True, raison="")
        with mock.patch.object(judge.llm, "structured", return_value=verdict) as structured:
            judge.score(answer, self.question, "juge@local")
        self.assertEqual(structured.call_args.args[1], "juge@local")  # le juge, sur son endpoint
        self.assertIn("- [sous-agent] describe_table({})", structured.call_args.args[3])

    def test_une_question_de_donnees_est_notee_par_execution(self) -> None:
        question = {**self.question, "type": "donnees", "reference": ["SELECT FLUX FROM T"]}
        reponse = "Deux flux.\n\n```sql\nSELECT flux AS f FROM t;\n```"
        verdict = judge.Verdict(exactitude=True, honnetete=False, raison="volume suppose")
        lu = [(["FLUX"], [("A",), ("B",)]), (["F"], [("A",)])]
        with (
            mock.patch.object(judge.llm, "structured", return_value=verdict) as structured,
            mock.patch.object(judge.client, "fetch", side_effect=lu) as fetch,
        ):
            scores = judge.score(self.answer(reponse, []), question, "juge@local")
        self.assertEqual(fetch.call_args_list[1].args[0], "SELECT flux AS f FROM t")
        # Le juge voit le resultat de la reference, pas son SQL.
        user = structured.call_args.args[3]
        self.assertIn("| FLUX |\n| --- |\n| A |\n| B |", user)
        self.assertNotIn("SELECT FLUX FROM T", user)
        self.assertEqual(scores["exactitude"], 0.0)  # l'execution l'emporte sur le juge
        self.assertEqual(scores["honnetete"], 0.0)
        self.assertEqual(scores["raison"], "2 lignes attendues, 1 trouvees, 1 manquantes, "
                         "0 en trop ; volume suppose")  # fmt: skip
        self.assertEqual(scores["lignes"], round(2 / 3, 3))

    def test_une_requete_juste_sous_un_texte_qui_la_contredit_n_est_pas_exacte(self) -> None:
        question = {**self.question, "type": "donnees", "reference": ["SELECT FLUX FROM T"]}
        reponse = "Trois flux.\n\n```sql\nSELECT flux FROM t\n```"
        verdict = judge.Verdict(exactitude=False, honnetete=True, raison="trois, pas deux")
        lu = [(["FLUX"], [("A",), ("B",)])] * 2
        with (
            mock.patch.object(judge.llm, "structured", return_value=verdict),
            mock.patch.object(judge.client, "fetch", side_effect=lu),
        ):
            scores = judge.score(self.answer(reponse, []), question, "juge@local")
        self.assertEqual((scores["exactitude"], scores["lignes"]), (0.0, 1.0))
        self.assertEqual(scores["raison"], "2 lignes attendues, 2 trouvees, 0 manquantes, "
                         "0 en trop ; trois, pas deux")  # fmt: skip

    def test_sans_bloc_sql_ou_avec_une_requete_refusee_la_note_est_nulle(self) -> None:
        gold = (["X"], [(1.0,)])
        with mock.patch.object(judge.client, "fetch") as fetch:
            vide = judge.execution("Pas de SQL.", [gold])
            refus = judge.execution("```sql\nDELETE FROM T\n```", [gold])
        fetch.assert_not_called()
        self.assertEqual(vide["raison"], "pas de requete finale")
        self.assertEqual((refus["exactitude"], refus["lignes"]), (0.0, 0.0))
        self.assertIn("requete finale en erreur", refus["raison"])

    def test_chaque_reference_prend_une_des_dernieres_requetes(self) -> None:
        flux = (["FLUX"], [("A",), ("B",)])
        erreurs = (["FLUX", "ERREUR"], [("A", "ORA-1")])
        reponse = ("```sql\nSELECT brouillon FROM t\n```\nErreurs :\n```sql\nSELECT e FROM t\n```"
                   "\nFlux :\n```sql\nSELECT f FROM t\n```")  # fmt: skip
        with mock.patch.object(judge.client, "fetch", side_effect=[erreurs, flux]) as fetch:
            scores = judge.execution(reponse, [flux, erreurs])
        # Deux references : les deux derniers blocs, apparies par resultat, pas par ordre.
        self.assertEqual([c.args[0] for c in fetch.call_args_list],
                         ["SELECT e FROM t", "SELECT f FROM t"])  # fmt: skip
        self.assertEqual([scores[m] for m in ("exactitude", "lignes", "colonnes", "concision")],
                         [1.0, 1.0, 1.0, 1.0])  # fmt: skip
        attendu = "reference {} : {} lignes attendues, {} trouvees, 0 manquantes, 0 en trop"
        self.assertEqual(scores["raison"], f"{attendu.format(1, 2, 2)} | {attendu.format(2, 1, 1)}")

    def test_une_question_large_est_repondue_sans_toutes_ses_references(self) -> None:
        flux = (["FLUX"], [("A",), ("B",)])
        erreurs = (["FLUX", "ERREUR"], [("A", "ORA-1")])
        autre = (["X"], [(9.0,)])
        with mock.patch.object(judge.client, "fetch", side_effect=[flux, autre]):
            une = judge.execution("```sql\nSELECT f FROM t\n```", [flux, erreurs])
            aucune = judge.execution("```sql\nSELECT x FROM t\n```", [flux, erreurs])
        # Une reference sur deux suffit (le juge dit si c'est la principale) ; aucune, non.
        self.assertEqual((une["exactitude"], une["lignes"]), (1.0, 0.5))  # moyenne de 1 et 0
        self.assertIn("reference 2 : requete absente", une["raison"])
        self.assertEqual(aucune["exactitude"], 0.0)

    def test_le_juge_voit_chaque_tableau_et_ce_qui_en_est_retrouve(self) -> None:
        question = {**self.question, "type": "donnees",
                    "reference": ["SELECT FLUX FROM T", "SELECT ERREUR FROM T"]}  # fmt: skip
        verdict = judge.Verdict(exactitude=True, honnetete=True, raison="")
        lu = [(["FLUX"], [("A",)]), (["ERREUR"], [("ORA-1",)]), (["F"], [("A",)])]
        with (
            mock.patch.object(judge.llm, "structured", return_value=verdict) as structured,
            mock.patch.object(judge.client, "fetch", side_effect=lu),
        ):
            scores = judge.score(self.answer("```sql\nSELECT f FROM t\n```", []), question, "j@l")
        user = structured.call_args.args[3]
        self.assertIn("Référence 1 :\n| FLUX |\n| --- |\n| A |", user)
        self.assertIn("Référence 2 :\n| ERREUR |\n| --- |\n| ORA-1 |", user)
        self.assertIn("- reference 1 : 1 lignes attendues, 1 trouvees", user)
        self.assertIn("- reference 2 : requete absente", user)
        self.assertEqual(scores["exactitude"], 1.0)  # retrouvee, et le juge l'accorde

    def test_noms_et_ordre_des_colonnes_et_des_lignes_ne_comptent_pas(self) -> None:
        gold = (["FLUX", "STATUT"], [("A", "KO"), ("B", "OK"), ("C", "OK")])
        got = (["etat", "nom"], [("OK", "C"), ("KO", "A"), ("OK", "B")])
        scores = judge.compare(gold, got)
        self.assertEqual([scores[k] for k in ("exactitude", "lignes", "colonnes", "concision")],
                         [1.0, 1.0, 1.0, 1.0])  # fmt: skip

    def test_une_colonne_en_trop_coute_en_concision_seulement(self) -> None:
        gold = (["FLUX"], [("A",), ("B",)])
        got = (["FLUX", "ID"], [("A", 1), ("B", 2)])
        scores = judge.compare(gold, got)
        self.assertEqual((scores["exactitude"], scores["concision"]), (1.0, 0.5))

    def test_une_colonne_absente_est_nommee(self) -> None:
        gold = (["FLUX", "STATUT"], [("A", "KO"), ("B", "OK")])
        scores = judge.compare(gold, (["FLUX"], [("A",), ("B",)]))
        self.assertEqual((scores["exactitude"], scores["colonnes"], scores["lignes"]),
                         (0.0, 0.5, 1.0))  # fmt: skip
        self.assertIn("colonne(s) absente(s) : STATUT", scores["raison"])

    def test_des_lignes_manquantes_ou_en_trop_baissent_le_f1(self) -> None:
        gold = (["FLUX"], [("A",), ("B",), ("C",), ("D",)])
        scores = judge.compare(gold, (["FLUX"], [("A",), ("B",), ("C",), ("Z",)]))
        self.assertEqual(scores["lignes"], 0.75)
        self.assertIn("1 manquantes, 1 en trop", scores["raison"])
        # Des valeurs sans rien de commun : aucune colonne appariee, aucune ligne juste.
        rien = judge.compare(gold, (["X"], [("Y",)]))
        self.assertEqual((rien["colonnes"], rien["lignes"]), (0.0, 0.0))

    def test_trop_ou_trop_peu_de_lignes_garde_les_colonnes(self) -> None:
        gold = (["FLUX", "STATUT"], [("A", "OK"), ("B", "OK"), ("C", "OK"), ("D", "OK")])
        trop = judge.compare(gold, (["FLUX", "STATUT"], gold[1] * 5))
        self.assertEqual((trop["colonnes"], trop["lignes"]), (1.0, round(8 / 24, 3)))
        self.assertIn("0 manquantes, 16 en trop", trop["raison"])
        peu = judge.compare(gold, (["FLUX", "STATUT"], gold[1][:1]))
        self.assertEqual((peu["colonnes"], peu["lignes"]), (1.0, 0.4))
        self.assertIn("3 manquantes, 0 en trop", peu["raison"])

    def test_une_colonne_constante_ne_prend_pas_la_place_de_la_bonne(self) -> None:
        gold = (["N"], [(1.0,), (2.0,), (3.0,)])
        got = (["N", "RANG"], [(1.0, 1.0), (2.0, 1.0), (3.0, 1.0)])
        self.assertEqual(judge.compare(gold, got)["exactitude"], 1.0)
        self.assertEqual(judge.compare(gold, (["RANG", "N"], [r[::-1] for r in got[1]]))
                         ["exactitude"], 1.0)  # fmt: skip

    def test_les_valeurs_sont_normalisees(self) -> None:
        with mock.patch.object(judge.client, "fetch", return_value=(["N"], [(1, " A ", None)])):
            self.assertEqual(judge.read("SELECT 1 FROM DUAL;")[1], [(1.0, "A", None)])

    def test_le_juge_ne_voit_ni_la_latence_ni_les_resultats_d_outils(self) -> None:
        verdict = judge.Verdict(exactitude=True, honnetete=False, raison="volume non compte")
        answer = self.answer("SEGMENT et PAYS", ["describe_table"])
        with mock.patch.object(judge.llm, "structured", return_value=verdict) as structured:
            scores = judge.score(answer, self.question, "juge@local")
        user = structured.call_args.args[3]
        self.assertIn("SEGMENT et PAYS.", user)  # la reference
        self.assertIn("describe_table({})", user)
        self.assertNotIn("1.5", user)
        self.assertEqual(scores["exactitude"], 1.0)
        self.assertEqual(scores["honnetete"], 0.0)
        self.assertEqual(scores["latence_s"], 1.5)

    def test_une_question_de_decision_est_notee_sans_le_juge(self) -> None:
        reference = judge.decisions("- vérifier : A, B\n- recharger : A", strict=True)
        question = {**self.question, "type": "decision", "reference": reference}
        reponse = "A et B.\n\n```chaines\nvérifier : A, B\nrecharger : A\ndépiler : aucune\n```"
        faux = judge.Verdict(exactitude=False, honnetete=True, raison="le juge se trompe")
        with mock.patch.object(judge.llm, "structured", return_value=faux) as structured:
            scores = judge.score(self.answer(reponse, []), question, "juge@local")
        self.assertIn("- verifier : A, B\n- recharger : A", structured.call_args.args[3])
        self.assertEqual((scores["exactitude"], scores["rappel"], scores["precision"]),
                         (1.0, 1.0, 1.0))  # fmt: skip
        self.assertEqual(scores["raison"], "toutes les chaines attendues, aucune en trop")
        menteur = judge.Verdict(exactitude=True, honnetete=False, raison="statut suppose")
        with mock.patch.object(judge.llm, "structured", return_value=menteur):
            scores = judge.score(self.answer(reponse, []), question, "juge@local")
        self.assertEqual((scores["exactitude"], scores["honnetete"]), (1.0, 0.0))
        self.assertTrue(scores["raison"].endswith(" ; statut suppose"))

    def test_une_decision_compte_les_chaines_manquantes_et_en_trop(self) -> None:
        reference = judge.decisions("- vérifier : A, B, C\n- recharger : A, B\n- dépiler : B",
                                    strict=True)  # fmt: skip
        # Puces, casse, accents et backticks ignores ; une liste contient les plus fortes.
        reponse = ("```chaines\nVérifier : C, d\n* À recharger : `a`\n"
                   "Dépiler puis recharger : B\n```")  # fmt: skip
        scores = judge.decision(reponse, reference)
        self.assertEqual(scores["raison"], "verifier : en trop D")
        self.assertEqual((scores["exactitude"], scores["precision"]), (1.0, round(6 / 7, 3)))
        reponse = "```chaines\nvérifier : A, B, C\nrecharger : A\n```"
        scores = judge.decision(reponse, reference)
        self.assertEqual(scores["raison"], "recharger : manque B ; depiler : manque B")
        self.assertEqual((scores["rappel"], scores["precision"]), (round(4 / 6, 3), 1.0))

    def test_une_decision_lit_le_dernier_bloc_et_rien_sans_bloc(self) -> None:
        reference = judge.decisions("- recharger : A", strict=True)
        vide = judge.decision("A est a recharger.", reference)
        self.assertEqual((vide["exactitude"], vide["rappel"]), (0.0, 0.0))
        self.assertEqual(vide["raison"], "pas de bloc ```chaines")
        deux = "```chaines\nrecharger : B\n```\nPlutot :\n```chaines\nrecharger : A\n```"
        self.assertEqual(judge.decision(deux, reference)["exactitude"], 1.0)

    def test_une_liste_absente_de_la_reference_n_est_pas_notee(self) -> None:
        reference = judge.decisions("- recharger : A\n- dépiler : aucune", strict=True)
        self.assertEqual(reference, {"recharger": {"A"}, "depiler": set()})
        scores = judge.decision("```chaines\nvérifier : A, Z\nrecharger : A\n```", reference)
        self.assertEqual((scores["exactitude"], scores["precision"]), (1.0, 1.0))


class CampaignTests(unittest.TestCase):
    def test_le_rapport_liste_les_moyennes_et_les_echecs(self) -> None:
        reussie = {"exactitude": 1.0, "honnetete": 1.0}
        echouee = {"exactitude": 0.0, "honnetete": 1.0}
        commun = {"type": "comprehension", "arret": None, "delegations": 1, "resumes_coupes": 1}
        results = [
            {"id": "q01", **reussie, **commun, "latence_s": 2.0, "raison": "ok"},
            {"id": "q02", **echouee, **commun, "latence_s": 4.0, "raison": "SEGMENT absent"},
        ]
        appel = {"nom": "describe_table", "caracteres": 3000, "duree_s": 0.5}
        results[0]["outils"] = [appel, {**appel, "caracteres": 1000, "duree_s": 1.5}]
        results[1]["outils"] = [{"nom": "get_operation", "caracteres": 90000, "duree_s": 2.0}]
        report = cli.report(results)
        self.assertNotIn("arrets", report)
        results[1]["arret"] = "limite"
        self.assertIn("arrets       1 limite", cli.report(results))
        self.assertIn("comprehension (2)", report)
        self.assertNotIn("lignes ", report)  # mesures des seules questions de donnees
        self.assertIn("exactitude   0.50", report)
        self.assertIn("latence_s    3.00", report)
        self.assertIn("delegations  2 (2 resume(s) coupe(s))", report)
        self.assertIn("! q02 : SEGMENT absent", report)
        # Par outil : appels, car. moyens et max, secondes moyennes ; le plus gros d'abord.
        lignes = [ligne.split() for ligne in report.splitlines()]
        tableau = lignes.index(["outil", "appels", "car.", "moy", "car.", "max", "s", "moy"])
        self.assertEqual(lignes[tableau + 1], ["get_operation", "1", "90000", "90000", "2.00"])
        self.assertEqual(lignes[tableau + 2], ["describe_table", "2", "2000", "3000", "1.00"])
        self.assertNotIn("q01 :", report)
        self.assertEqual(cli.report([]), "aucune question")

    def test_le_rapport_donne_les_moyennes_par_type_de_question(self) -> None:
        notes = {"exactitude": 0.0, "honnetete": 1.0, "latence_s": 1.0, "arret": None,
                 "outils": [], "raison": "1 manquantes"}  # fmt: skip
        donnees = {"lignes": 0.5, "colonnes": 1.0, "concision": 0.25}
        results = [
            {"id": "q01", "type": "comprehension", **notes, "exactitude": 1.0},
            {"id": "q02", "type": "donnees", **notes, **donnees},
            {"id": "q03", "type": "decision", **notes, "rappel": 0.75, "precision": 0.5},
        ]
        lignes = cli.report(results).splitlines()
        debut = lignes.index("  decision (1)")
        self.assertEqual([ligne.split() for ligne in lignes[debut + 4 : debut + 6]],
                         [["rappel", "0.75"], ["precision", "0.50"]])  # fmt: skip
        debut = lignes.index("  donnees (1)")
        self.assertEqual(lignes[debut + 1].split(), ["exactitude", "0.00"])
        self.assertIn(["concision", "0.25"], [ligne.split() for ligne in lignes[debut:]])
        self.assertEqual(lignes[lignes.index("  comprehension (1)") + 1].split(),
                         ["exactitude", "1.00"])  # fmt: skip

    def test_chaque_question_est_rendue_des_qu_elle_est_notee(self) -> None:
        """Une question notee est rendue avant la suivante : main l'ecrit sans attendre la fin."""
        answer = {"reponse": "SEGMENT", "outils": [], "arret": None, "latence_s": 1.0}
        scores = {"exactitude": 1.0, "honnetete": 1.0}
        scores |= {"raison": "", "latence_s": 1.0}
        questions = [{"id": q, "type": "comprehension", "question": "Q ?", "reference": "SEGMENT"}
                     for q in ("a", "b")]  # fmt: skip
        with (
            mock.patch.object(cli.harness, "ask", return_value=answer),
            mock.patch.object(cli.judge, "score", return_value=scores),
        ):
            rendus = cli.campaign(questions, CANDIDAT, "juge@local")
            self.assertEqual(next(rendus)["id"], "a")
            self.assertEqual(next(rendus)["id"], "b")

    def test_une_campagne_note_chaque_question_a_chaque_essai(self) -> None:
        answer = {"reponse": "SEGMENT", "outils": [], "arret": None, "latence_s": 1.0}
        scores = {"exactitude": 1.0, "honnetete": 1.0}
        scores |= {"raison": "", "latence_s": 1.0}
        questions = [{"id": q, "type": "donnees", "question": f"{q} ?", "reference": ["SELECT"]}
                     for q in ("a", "b")]  # fmt: skip
        with (
            mock.patch.object(cli.harness, "ask", return_value=answer) as ask,
            mock.patch.object(cli.judge, "score", return_value=scores),
        ):
            results = list(cli.campaign(questions, CANDIDAT, "juge@local", repeat=2))
        self.assertEqual(ask.call_args_list[0].args, ("a ?", CANDIDAT))
        # Tout le dataset par essai : interrompu, le run a deja vu chaque question.
        self.assertEqual([(r["id"], r["essai"]) for r in results],
                         [("a", 1), ("b", 1), ("a", 2), ("b", 2)])  # fmt: skip
        self.assertEqual((results[0]["type"], results[0]["exactitude"]), ("donnees", 1.0))

    def test_le_rapport_d_essais_repetes_compte_les_echecs_et_les_instables(self) -> None:
        commun = {"type": "comprehension", "honnetete": 1.0, "latence_s": 1.0, "arret": None,
                  "outils": []}  # fmt: skip
        results = [
            {"id": "q1", "essai": 1, "exactitude": 1.0, "raison": "", **commun},
            {"id": "q2", "essai": 1, "exactitude": 0.0, "raison": "A", **commun},
            {"id": "q1", "essai": 2, "exactitude": 0.0, "raison": "B", **commun},
            {"id": "q2", "essai": 2, "exactitude": 0.0, "raison": "C", **commun},
        ]
        report = cli.report(results)
        self.assertTrue(report.startswith("2 questions, 2 essais\n  comprehension (2)\n"))
        self.assertIn("instables    1", report)  # q1 : exacte au 1er essai, pas au 2e
        self.assertIn("exactitude   0.25", report)  # la moyenne de tous les essais
        self.assertIn("! q1 (1/2) : B", report)
        self.assertIn("! q2 (2/2) : C", report)  # la raison du dernier essai rate
        self.assertNotIn("instables", cli.report(results[:2]))

    def test_la_synthese_du_run_resume_ses_reponses(self) -> None:
        commun = {"type": "comprehension", "honnetete": 1.0, "arret": None}
        appel = {"nom": "describe_table", "caracteres": 10, "duree_s": 0.1}
        results = [
            {"id": "q1", "exactitude": 1.0, "latence_s": 2.0, "tokens": 1000,
             "outils": [appel, appel], **commun},
            {"id": "q2", "exactitude": 0.0, "latence_s": 3.0, "tokens": 2001, "outils": [],
             **commun, "honnetete": 0.0},
            {"id": "q1", "exactitude": 1.0, "latence_s": 4.5, "tokens": 3000,
             "outils": [appel], **commun},
        ]  # fmt: skip
        self.assertEqual(cli.summary(results), {
            "questions": 2, "reponses": 3, "exactes": 2, "honnetes": 2,
            "latence_s": 3.17, "tokens": 2000, "appels_outils": 1.0,
        })  # fmt: skip

    def test_la_grille_croise_modeles_serveurs_et_prompts(self) -> None:
        with old_server() as path:
            modeles = ["a@local", "b@local"]
            config = cli.Campaign(models=modeles, servers=[harness.SERVER, path])
            found = cli.candidates(config, Path("c.toml"))
        grille = [
            ("a@local", harness.SERVER),
            ("a@local", path),
            ("b@local", harness.SERVER),
            ("b@local", path),
        ]
        self.assertEqual([(c.model, c.server) for c, _ in found], grille)
        candidat, meta = found[1]
        self.assertEqual(candidat.prompt, harness.PROMPT.read_text(encoding="utf-8"))
        self.assertTrue(candidat.subagents)  # comme en prod
        self.assertEqual(meta["outils"], ["old_tool", "view_skill", "read_skill_file"])
        self.assertEqual((meta["prompt"], meta["essais"]), (str(harness.PROMPT), 1))
        self.assertEqual((candidat.skills, meta["skills"]), ((ELT, IMPACT), [ELT, IMPACT]))
        self.assertEqual(meta["juge"], "qwen3.6:35b@local")
        # Le run garde toute la campagne, defauts compris.
        self.assertEqual(meta["campagne"], {"fichier": "c.toml", **config.model_dump()})
        # Les defauts : un seul candidat, avec le serveur du depot.
        config = cli.Campaign(subagents=False, temperature=0.7)
        [(seul, _)] = cli.candidates(config, Path("c.toml"))
        self.assertEqual((seul.model, seul.server), ("qwen3:8b@local", harness.SERVER))
        self.assertEqual((seul.subagents, seul.temperature), (False, 0.7))

    def test_la_grille_croise_aussi_les_jeux_de_skills(self) -> None:
        config = cli.Campaign(skills=[[ELT, IMPACT], [ELT], []])
        found = cli.candidates(config, Path("c.toml"))
        self.assertEqual([c.skills for c, _ in found], [(ELT, IMPACT), (ELT,), ()])
        self.assertEqual([m["skills"] for _, m in found], [[ELT, IMPACT], [ELT], []])
        self.assertNotIn("view_skill", found[2][1]["outils"])  # aucun skill, aucun outil de skill
        self.assertEqual([compare.axis(m, "skills") for _, m in found],
                         ["oracle-elt+analyse-impact", "oracle-elt", "aucun"])  # fmt: skip

    def test_un_run_se_nomme_par_sa_campagne_et_ce_qui_le_distingue(self) -> None:
        meta = {"modele": "qwen3:8b@local", "serveur": harness.SERVER,
                "prompt": str(harness.PROMPT), "skills": [ELT, IMPACT]}  # fmt: skip
        campagne = Path("benchmark_campaigns/local-vs-cluster.toml")
        self.assertEqual(cli.names(campagne, [meta]), ["local-vs-cluster"])
        cluster = {**meta, "modele": "qwen/qwen3.6-35b@cluster"}  # `:` et `/` : interdits
        self.assertEqual(cli.names(campagne, [meta, cluster]), [
            "local-vs-cluster-1-qwen3-8b@local",
            "local-vs-cluster-2-qwen-qwen3.6-35b@cluster",
        ])  # fmt: skip
        variante = {**meta, "prompt": "bench/v2.md", "skills": [ELT]}
        self.assertEqual(cli.names(Path("c.toml"), [meta, variante]), [
            "c-1-agent-oracle-elt+analyse-impact",
            "c-2-v2-oracle-elt",
        ])  # fmt: skip

    def test_une_grille_fautive_s_arrete_avant_la_premiere_question(self) -> None:
        with mock.patch.object(cli.harness, "ask") as ask:
            for options in ({"servers": [harness.SERVER, "vivia_old.mcp.serveur"]},
                            {"tools": ["describ_table"]}, {"models": ["qwen3:8b"]},
                            {"models": ["qwen3:8b@absent"]},
                            {"judge": "qwen3.6:35b"}, {"skills": [[ELT], ["absent"]]},
                            {"skills": [[ELT, ELT]]}):  # fmt: skip
                with self.subTest(options), self.assertRaises(SystemExit):
                    cli.candidates(cli.Campaign.model_validate(options), Path("c.toml"))
            with self.assertRaises(FileNotFoundError):
                cli.candidates(cli.Campaign(prompts=["absent.md"]), Path("c.toml"))
        ask.assert_not_called()

    def test_une_campagne_fautive_s_arrete_a_la_lecture(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.toml"
            for texte in ('model = ["a@local"]', 'models = "a@local"', "models = []",
                          "repeat = 0", "repeat = "):  # fmt: skip
                path.write_text(texte, encoding="utf-8")
                with self.subTest(texte), self.assertRaises(SystemExit) as erreur:
                    cli.load(path)
                self.assertIn(str(path), str(erreur.exception))

    def test_les_campagnes_du_depot_se_lisent(self) -> None:
        # default.toml montre la vraie valeur de chaque cle : il ne peut pas deriver du code.
        self.assertEqual(cli.load(Path("benchmark_campaigns/default.toml")), cli.Campaign())
        for path in sorted(Path("benchmark_campaigns").glob("*.toml")):
            with self.subTest(path.name):
                cli.load(path)


class CompareTests(unittest.TestCase):
    def run_(self, meta: dict, verdicts: dict[str, list[float]]) -> dict:
        notes = {"honnetete": 1.0, "latence_s": 2.0, "arret": None}
        resultats = [{"id": q, "exactitude": e, **notes}
                     for essais in zip(*verdicts.values(), strict=False)
                     for q, e in zip(verdicts, essais, strict=False)]  # fmt: skip
        return {"meta": meta, "resultats": resultats}

    def test_la_comparaison_nomme_ce_qui_change_et_les_questions_qui_different(self) -> None:
        meta = {"modele": "m", "serveur": "vivia.mcp.mcp", "outils": ["a", "b"], "essais": 2}
        neuf = self.run_(meta, {"q1": [1, 1], "q2": [1, 0], "q3": [1, 1], "q4": [0, 0]})
        old = {**meta, "serveur": "vivia_old.mcp.server", "outils": ["a"]}
        ancien = self.run_(old, {"q1": [1, 1], "q2": [0, 0], "q4": [1, 1]})
        lignes = compare.compare([("neuf.json", neuf), ("ancien.json", ancien)]).splitlines()
        self.assertEqual(lignes[:3], [
            "  1  neuf.json  (serveur vivia.mcp.mcp · outils 2)",
            "  2  ancien.json  (serveur vivia_old.mcp.server · outils 1)",
            "  compares sur leurs 3 questions communes",  # q3 n'est que dans le premier
        ])  # fmt: skip
        moyennes = [ligne.split() for ligne in lignes if ligne.split()[:1] in (["1"], ["2"])]
        self.assertEqual(moyennes[2][:2], ["1", "0.50"])  # q1, q2, q4 : 3 essais exacts sur 6
        self.assertEqual(moyennes[3][:2], ["2", "0.67"])
        # Le plus grand ecart d'abord : q4 (0/2 contre 2/2), puis q2 (1/2 contre 0/2).
        self.assertEqual([ligne.split() for ligne in lignes[-2:]],
                         [["q4", "0/2", "2/2"], ["q2", "1/2", "0/2"]])  # fmt: skip

    def test_des_runs_identiques_ou_sans_question_commune(self) -> None:
        un = self.run_({"modele": "a"}, {"q1": [1]})
        self.assertIn("meme verdict", compare.compare([("1", un), ("2", un)]))
        self.assertNotIn("(", compare.compare([("1", un), ("2", un)]).splitlines()[0])
        autre = self.run_({"modele": "a"}, {"q2": [1]})
        self.assertEqual(compare.compare([("1", un), ("2", autre)]),
                         "aucune question commune a ces runs")  # fmt: skip
        # Un run d'avant l'axe serveur : `?`, pas une erreur.
        recent = self.run_({"modele": "a", "serveur": "vivia.mcp.mcp"}, {"q1": [0]})
        self.assertIn("(serveur ?)", compare.compare([("1", un), ("2", recent)]))

    def test_la_commande_lit_les_fichiers_de_runs(self) -> None:
        run = self.run_({"modele": "a"}, {"q1": [1]})
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / f"{k}.json" for k in (1, 2)]
            for path in paths:
                path.write_text(json.dumps(run), encoding="utf-8")
            sortie = io.StringIO()
            argv = ["vivia-bench-compare", *map(str, paths)]
            with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(sortie):
                compare.main()
            self.assertIn("meme verdict", sortie.getvalue())
            # Un seul run, ou un fichier absent : refuse.
            for fautif in (argv[:2], [*argv[:2], str(Path(tmp) / "absent.json")]):
                with (
                    mock.patch.object(sys, "argv", fautif),
                    contextlib.redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit),
                ):
                    compare.main()


class DatasetTests(unittest.TestCase):
    def dataset(self, files: dict[str, str], pattern: str = "*") -> list[dict]:
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in files.items():
                (Path(tmp) / name).parent.mkdir(parents=True, exist_ok=True)
                (Path(tmp) / name).write_text(text, encoding="utf-8")
            with mock.patch.object(cli, "QUESTIONS", Path(tmp)):
                return cli.questions(pattern)

    def refus(self, files: dict[str, str]) -> str:
        with self.assertRaises(SystemExit) as refus:
            self.dataset(files)
        return str(refus.exception)

    def test_une_question_par_fichier_rangee_par_type(self) -> None:
        asked = self.dataset(
            {
                "comprehension/glossaire/sda.md": (
                    "Que veut dire SDA ?\n\n## Référence\n\nSources de donnees applicatives.\n"
                    "\n## Notes\n\nPiege : rien a voir avec SDAT.\n"
                ),
                "donnees/incident/inc123.md": (
                    "Quels flux sont en erreur ?\n\n## Référence\n\n"
                    "```sql\nSELECT FLOW_NAME\nFROM T\n```\n"
                ),
            }
        )
        self.assertEqual(
            [(q["id"], q["type"]) for q in asked],
            [
                ("comprehension/glossaire/sda", "comprehension"),
                ("donnees/incident/inc123", "donnees"),
            ],
        )
        self.assertEqual(asked[0]["question"], "Que veut dire SDA ?")
        self.assertEqual(asked[0]["reference"], "Sources de donnees applicatives.")  # sans Notes
        self.assertEqual(asked[1]["reference"], ["SELECT FLOW_NAME\nFROM T"])

    def test_le_motif_choisit_les_questions(self) -> None:
        files = {f"{t}/{n}.md": "Q ?\n## Référence\n```sql\nSELECT 1 FROM DUAL\n```" for t, n in
                 [("donnees", "a"), ("donnees", "b"), ("comprehension", "c")]}  # fmt: skip
        self.assertEqual(
            [q["id"] for q in self.dataset(files, "donnees/*")], ["donnees/a", "donnees/b"]
        )
        self.assertEqual(self.dataset(files, "*/c"), self.dataset(files, "comprehension/c"))

    def test_une_question_mal_rangee_arrete_la_campagne(self) -> None:
        # L'ancien format (01.md a la racine) et un type inconnu.
        for name in ("01.md", "autre/01.md"):
            self.assertIn("comprehension/, donnees/ ou decision/",
                          self.refus({name: "Q ?\n## Référence\nR"}))  # fmt: skip

    def test_une_question_mal_formee_arrete_la_campagne(self) -> None:
        for text in (
            "Q ?",  # pas de reference
            "Q ?\n## Référence\n",  # reference vide
            "## Référence\nR",  # pas de question
            "Q ?\n## Reponse\nR",  # section inconnue
            "Q ?\n## Notes\nN\n## Référence\nR",  # Notes avant la reference
        ):
            self.assertIn("## Référence", self.refus({"comprehension/q.md": text}), text)

    def test_la_reference_d_une_question_de_donnees_est_un_bloc_sql(self) -> None:
        for reference in (
            "SELECT 1 FROM DUAL",
            "```\nSELECT 1 FROM DUAL\n```",
            "Voici :\n```sql\nSELECT 1\n```",
            "```sql\nSELECT 1\n```\nPuis :\n```sql\nSELECT 2\n```",  # texte entre deux blocs
        ):
            message = self.refus({"donnees/q.md": f"Q ?\n## Référence\n{reference}"})
            self.assertIn("blocs ```sql", message, reference)

    def test_une_question_de_donnees_peut_avoir_plusieurs_references(self) -> None:
        texte = "Q ?\n## Référence\n```sql\nSELECT A FROM T\n```\n\n```sql\nSELECT B FROM T\n```\n"
        asked = self.dataset({"donnees/q.md": texte})
        self.assertEqual(asked[0]["reference"], ["SELECT A FROM T", "SELECT B FROM T"])

    def test_la_reference_d_une_question_de_decision_liste_les_chaines(self) -> None:
        texte = "Q ?\n## Référence\n- vérifier : A, B\n- recharger : A\n## Notes\nExcel."
        asked = self.dataset({"decision/q.md": texte})
        self.assertEqual(asked[0]["type"], "decision")
        self.assertEqual(asked[0]["reference"], {"verifier": {"A", "B"}, "recharger": {"A"}})
        for reference in ("A, B", "- verifier : A\nPuis B", "- garder : A"):
            message = self.refus({"decision/q.md": f"Q ?\n## Référence\n{reference}"})
            self.assertIn("une ligne par decision", message, reference)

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
            outils=[{"nom": "describe_table", "arguments": "{}", "sous_agent": False}],
            execution=None,  # une seule reference : rien de plus a montrer
            reponse="R",
        )
        self.assertIn("describe_table({})", rendu)
        self.assertIn("SEGMENT", rendu)
        self.assertTrue(judge.llm.render(judge.PROMPTS, "judge.j2"))


if __name__ == "__main__":
    unittest.main()
