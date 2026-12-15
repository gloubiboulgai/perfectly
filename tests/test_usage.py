"""Usage de l'assistant, sans Open WebUI ni LLM : les deux sont remplaces par des faux."""

import csv
import tempfile
import unittest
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


# Supprime depuis : il n'est plus que dans la copie prise par son vote.
DELETED = {
    "id": "c3",
    "user_id": "u2",
    "created_at": T0 + 200,
    "chat": {
        "history": {
            "messages": {
                "m4": message("user", "D'ou vient P_FLUX ?", T0 + 200, ("a4",)),
                "a4": message("assistant", "...", T0 + 205, model="vivia-ai"),
            }
        }
    },
}
# Le chat d'un sous-agent : interne, jamais une question d'utilisateur.
SUBAGENT = {
    "id": "s1",
    "user_id": "u2",
    "created_at": T0 + 300,
    "meta": {"internal": True, "type": "subagent"},
    "chat": {"history": {"messages": {"m5": message("user", "Trace MONTANT", T0 + 300, ("a5",))}}},
}


def feedback(message_id: str, rating: object, updated: int, chat: dict, **data: object) -> dict:
    return {"meta": {"chat_id": chat["id"], "message_id": message_id},
            "data": {"rating": rating, **data}, "updated_at": updated,
            "snapshot": {"chat": chat}}  # fmt: skip


FEEDBACKS = [
    feedback("a1", "1", T0 + 20, CHATS[0]),
    # Sur la reponse regeneree, la derniere : c'est le vote de la question.
    feedback("a1b", -1, T0 + 30, CHATS[0], comment="Il manque\n2025."),
    feedback("a4", 1, T0 + 210, DELETED),  # change d'avis : le dernier vote compte
    feedback("a4", -1, T0 + 206, DELETED),
    feedback("a5", -1, T0 + 310, SUBAGENT),
    {"meta": {"message_id": "a1"}, "data": {"reason": "brouillon"}, "updated_at": T0 + 40},
]


def fake_structured(schema: type, model: str, system: str, user: str) -> usage.Classement:
    """Une relance prend la categorie de sa question precedente, que le prompt doit porter."""
    if "Combien" in user:
        return usage.Classement(categorie="donnees")
    return usage.Classement(categorie="lignage" if "P_FLUX" in user else "documentation")


class SourcesTests(unittest.TestCase):
    def test_openwebui_keeps_what_users_wrote(self) -> None:
        found = usage.openwebui_questions(CHATS, {})
        self.assertEqual(
            [(q.user, q.chat, q.text, q.model) for q in found],
            [
                ("u1", "c1", "Combien de clients par segment ?", "vivia-dwh"),
                ("u1", "c1", "et pour 2025 ?", ""),
                ("u2", "c2", "Que veut dire SDA ?", ""),
            ],
        )
        self.assertEqual([q.date.timestamp() for q in found], [T0, T0 + 60, T0 + 100])

    def test_a_question_gets_the_vote_of_its_last_rated_answer(self) -> None:
        voted = usage.votes(FEEDBACKS)
        self.assertEqual({m: d["rating"] for m, d in voted.items()},
                         {"a1": "1", "a1b": -1, "a4": 1, "a5": -1})  # fmt: skip
        found = usage.openwebui_questions([*CHATS, DELETED, SUBAGENT], voted)
        self.assertEqual(
            [(q.chat, q.vote, q.comment) for q in found],
            [("c1", -1, "Il manque 2025."), ("c1", 0, ""), ("c2", 0, ""), ("c3", 1, "")],
        )

    def test_merge_counts_a_question_in_a_chat_and_in_a_vote_copy_once(self) -> None:
        found = usage.merge(usage.openwebui_questions([DELETED, *CHATS, CHATS[0]], {}))
        self.assertEqual([q.date.timestamp() for q in found], [T0, T0 + 60, T0 + 100, T0 + 200])


class ClassifyTests(unittest.TestCase):
    def test_prompt_describes_every_category(self) -> None:
        system = llm.render(usage.PROMPTS, "system.j2")
        for category in usage.CATEGORIES:
            self.assertIn(f"- {category} :", system)

    def test_a_follow_up_is_sent_with_the_previous_question(self) -> None:
        questions = usage.merge(usage.openwebui_questions(CHATS, {}))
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
            usage.classify(usage.merge(usage.openwebui_questions(CHATS, {})), cache)
            usage.classify(usage.merge(usage.openwebui_questions(CHATS, {})), cache)
        self.assertEqual(model.call_count, 3)
        self.assertEqual(len(cache), 3)


class MainTests(unittest.TestCase):
    def run_main(self, store: Path, model: mock.Mock) -> None:
        api = mock.Mock()
        api.call.side_effect = lambda method, path: {
            "/api/v1/chats/all/db": CHATS,
            "/api/v1/evaluations/feedbacks/all/export": FEEDBACKS,
            "/api/v1/users/all": {"users": USERS, "total": 2},
        }[path]
        cfg = {"openwebui": {"url": "http://w"}, "admin": {}}
        with (
            mock.patch.object(usage, "STORE", store),
            mock.patch.object(usage, "load_config", return_value=cfg),
            mock.patch.object(usage, "OpenWebUI", return_value=api),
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

        self.assertEqual(model.call_count, 4)  # 3 dans les chats, 1 d'un chat supprime
        self.assertEqual({p.name: p.read_bytes() for p in store.iterdir()}, first)
        with (store / "questions.csv").open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(
            [(r["utilisateur"], r["groupes"], r["categorie"], r["vote"]) for r in rows],
            [
                ("Alice", "osiria", "donnees", "-1"),
                ("Alice", "osiria", "donnees", ""),
                ("Bob", "", "documentation", ""),
                ("Bob", "", "lignage", "1"),
            ],
        )
        rapport = (store / "rapport.md").read_text(encoding="utf-8")
        self.assertIn("4 questions de 2 utilisateurs", rapport)
        self.assertIn("Reponses notees : 1 👍, 1 👎.", rapport)
        self.assertIn("| Alice | osiria | 2 | 1 | 1 |", rapport)
        self.assertIn("| donnees | 2 | 50% | 1 |  | 1 |", rapport)
        self.assertIn("| lignage | 1 | 25% | 1 | 1 |  |", rapport)
        self.assertIn("· Alice 👎 : Combien de clients par segment ?", rapport)
