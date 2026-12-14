"""Usage de l'assistant, sans Open WebUI, Phoenix ni LLM : les trois sont remplaces par des faux."""

import csv
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from vivia import llm, usage

T0 = 1_764_000_000  # timestamp Open WebUI, en secondes


def message(role: str, content: object, t: int, children: tuple = (), **extra: object) -> dict:
    return {
        "role": role,
        "content": content,
        "timestamp": t,
        "childrenIds": list(children),
        **extra,
    }


CHATS = [
    {
        "id": "c1",
        "user_id": "u1",
        "created_at": T0,
        "chat": {
            "history": {
                "messages": {
                    "m1": message("user", "Combien de clients\npar segment ?", T0, ("a1", "a1b")),
                    "a1": message("assistant", "...", T0 + 5, model="vivia-dwh"),
                    "a1b": message("assistant", "...", T0 + 9, model="vivia-dwh"),  # regeneree
                    # Parties de texte ; timestamp en millisecondes.
                    "m2": message(
                        "user", [{"type": "text", "text": "et pour 2025 ?"}], T0 * 1000 + 60_000
                    ),
                    # Ecrits par Open WebUI, pas par l'utilisateur.
                    "r1": message("user", "Subagent report", T0 + 90, meta={"internal": True}),
                    "img": message("user", [{"type": "image_url", "image_url": "x"}], T0 + 95),
                }
            }
        },
    },
    {
        "id": "c2",
        "user_id": "u1",
        "created_at": T0 + 100,
        "chat": {
            "history": {
                # Chat partage : le message dit son auteur ; sans timestamp, la date du chat.
                "messages": {"m3": message("user", "Que veut dire SDA ?", 0, user_id="u2")}
            }
        },
    },
]
USERS = [
    {"id": "u1", "name": "Alice", "email": "alice@x", "groups": [{"name": "osiria"}]},
    {"id": "u2", "name": "Bob", "email": "bob@x", "groups": []},
]


def turn(chat: str, message_id: str, question: str, start: str) -> dict:
    attrs = {"session.id": chat, "user.id": "u2", "input.value": question,
             "openwebui.message.id": message_id, "llm.model_name": "qwen3:8b"}  # fmt: skip
    return {"name": usage.TURN, "context": {"trace_id": "t"}, "start_time": start,
            "attributes": attrs}  # fmt: skip


TURNS = [
    turn("c1", "a1", "Combien de clients par segment ?", "2025-11-24T16:00:05+00:00"),  # connu
    turn("temporary:9", "x1", "D'ou vient P_FLUX ?", "2025-11-25T09:00:00+00:00"),
    turn("temporary:9", "x2", "D'ou vient P_FLUX ?", "2025-11-25T09:01:00+00:00"),  # regeneree
    turn("s1", "y1", "Trace la colonne MONTANT", "2025-11-25T09:00:30+00:00"),  # sous-agent
]
DELEGATIONS = [
    {"name": usage.DELEGATION, "attributes": {"output.value": "Subagent chat: s1\n\nok"}}
]


def fake_structured(schema: type, model: str, system: str, user: str) -> usage.Classement:
    """Une relance prend la categorie de sa question precedente, que le prompt doit porter."""
    if "Combien" in user:
        return usage.Classement(categorie="donnees")
    return usage.Classement(categorie="lignage" if "P_FLUX" in user else "documentation")


class SourcesTests(unittest.TestCase):
    def test_openwebui_keeps_what_users_wrote(self) -> None:
        found = usage.openwebui_questions(CHATS)
        self.assertEqual(
            [(q.user, q.chat, q.text, q.model) for q in found],
            [
                ("u1", "c1", "Combien de clients par segment ?", "vivia-dwh"),
                ("u1", "c1", "et pour 2025 ?", ""),
                ("u2", "c2", "Que veut dire SDA ?", ""),
            ],
        )
        self.assertEqual([q.date.timestamp() for q in found], [T0, T0 + 60, T0 + 100])

    def test_phoenix_adds_only_what_openwebui_lacks(self) -> None:
        known = {m for chat in CHATS for m in chat["chat"]["history"]["messages"]}
        found = usage.phoenix_questions(TURNS, DELEGATIONS, known)
        # c1 est dans Open WebUI ; s1 est le chat d'un sous-agent.
        self.assertEqual({q.chat for q in found}, {"temporary:9"})
        self.assertEqual({q.source for q in found}, {"phoenix"})

    def test_merge_counts_a_regenerated_turn_once(self) -> None:
        found = usage.merge(usage.phoenix_questions(TURNS, DELEGATIONS, set()))
        self.assertEqual(
            [(q.chat, q.date) for q in found],
            [(t["attributes"]["session.id"], datetime.fromisoformat(t["start_time"]))
             for t in TURNS[:2]],
        )  # fmt: skip

    def test_spans_reads_every_page_and_keeps_the_named_spans(self) -> None:
        pages = {
            None: {"data": [TURNS[0], {"name": "llm.call.1"}], "next_cursor": "p2"},
            "p2": {"data": [TURNS[1]], "next_cursor": None},
        }
        cursors = []

        def get(url: str, params: dict, **_: object) -> mock.Mock:
            cursors.append(params.get("cursor"))
            self.assertEqual(url, "http://p/v1/projects/open-webui/spans")
            return mock.Mock(json=lambda: pages[params.get("cursor")])

        with mock.patch.object(usage.httpx, "get", get):
            found = usage.spans("http://p/", "open-webui", usage.TURN)
        self.assertEqual(found, TURNS[:2])  # un Phoenix ancien ignore `name`
        self.assertEqual(cursors, [None, "p2"])


class ClassifyTests(unittest.TestCase):
    def test_prompt_describes_every_category(self) -> None:
        system = llm.render(usage.PROMPTS, "system.j2")
        for category in usage.CATEGORIES:
            self.assertIn(f"- {category} :", system)

    def test_a_follow_up_is_sent_with_the_previous_question(self) -> None:
        questions = usage.merge(usage.openwebui_questions(CHATS))
        cache: dict[str, str] = {}
        with mock.patch.object(llm, "structured", side_effect=fake_structured) as model:
            usage.classify(questions, cache)
        self.assertEqual([q.category for q in questions], ["donnees", "donnees", "documentation"])
        follow_up = model.call_args_list[1].args[3]
        self.assertIn("Question précédente", follow_up)
        self.assertIn("Combien de clients", follow_up)

    def test_a_classified_question_is_not_sent_again(self) -> None:
        cache: dict[str, str] = {}
        with mock.patch.object(llm, "structured", side_effect=fake_structured) as model:
            usage.classify(usage.merge(usage.openwebui_questions(CHATS)), cache)
            usage.classify(usage.merge(usage.openwebui_questions(CHATS)), cache)
        self.assertEqual(model.call_count, 3)
        self.assertEqual(len(cache), 3)


class MainTests(unittest.TestCase):
    def run_main(self, store: Path, model: mock.Mock) -> None:
        api = mock.Mock()
        api.call.side_effect = lambda method, path: {
            "/api/v1/chats/all/db": CHATS,
            "/api/v1/users/all": {"users": USERS, "total": 2},
        }[path]
        cfg = {
            "openwebui": {"url": "http://w"},
            "admin": {},
            "phoenix": {"url": "http://p"},
            "functions": [{"id": "phoenix_tracing", "valves": {"project_name": "open-webui"}}],
        }
        spans = {usage.TURN: TURNS, usage.DELEGATION: DELEGATIONS}
        with (
            mock.patch.object(usage, "STORE", store),
            mock.patch.object(usage, "load_config", return_value=cfg),
            mock.patch.object(usage, "OpenWebUI", return_value=api),
            mock.patch.object(usage, "spans", lambda endpoint, project, name: spans[name]),
            mock.patch.object(llm, "structured", model),
            mock.patch("sys.argv", ["vivia-usage"]),
            mock.patch("builtins.print"),
        ):
            usage.main()

    def test_a_second_run_asks_nothing_and_writes_the_same_files(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = Path(folder.name)
        model = mock.Mock(side_effect=fake_structured)

        self.run_main(store, model)
        first = {p.name: p.read_bytes() for p in store.iterdir()}
        self.run_main(store, model)

        self.assertEqual(model.call_count, 4)  # 3 questions d'Open WebUI, 1 de Phoenix
        self.assertEqual({p.name: p.read_bytes() for p in store.iterdir()}, first)
        with (store / "questions.csv").open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(
            [(r["utilisateur"], r["groupes"], r["source"], r["categorie"]) for r in rows],
            [
                ("Alice", "osiria", "openwebui", "donnees"),
                ("Alice", "osiria", "openwebui", "donnees"),
                ("Bob", "", "openwebui", "documentation"),
                ("Bob", "", "phoenix", "lignage"),
            ],
        )
        rapport = (store / "rapport.md").read_text(encoding="utf-8")
        self.assertIn("4 questions de 2 utilisateurs", rapport)
        self.assertIn("| Alice | osiria | 2 | 1 | 1 |", rapport)
        self.assertIn("| lignage | 1 | 25% | 1 |", rapport)
