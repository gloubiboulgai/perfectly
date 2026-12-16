"""App `ui://vivia/display` : le modele recoit le texte, l'app le `meta` dans `_meta`."""

import unittest
from unittest import mock

from fastmcp import Client

from vivia import display
from vivia.mcp import mcp
from vivia.oracle import client


class DisplayTests(unittest.TestCase):
    def test_a_table_keeps_the_text_as_is_and_gives_the_rows_to_the_app(self) -> None:
        # Pas de "l'utilisateur voit" : un sous-agent recoit le meme texte, sans tableau visible.
        shown = display.table("texte", "SELECT A FROM T", ["A"], [(1,), (None,)])
        self.assertEqual(shown, "texte")
        meta = {"view": "table", "title": "SELECT A FROM T", "columns": ["A"],
                "rows": [[1], [None]], "cut": False}  # fmt: skip
        self.assertEqual(shown.meta, meta)

    def test_rows_beyond_the_budget_are_cut(self) -> None:
        with mock.patch.object(display, "CHARS", 30):
            shown = display.table("t", "titre", ["A"], [("x" * 10,)] * 5)
        assert shown.meta
        self.assertEqual((len(shown.meta["rows"]), shown.meta["cut"]), (2, True))

    def test_an_empty_table_still_shows_its_title_and_columns(self) -> None:
        shown = display.table("vide", "SELECT A FROM T WHERE 1 = 0", ["A"], [])
        self.assertEqual(shown, "vide")
        assert shown.meta
        self.assertEqual(shown.meta["title"], "SELECT A FROM T WHERE 1 = 0")
        self.assertEqual(shown.meta["columns"], ["A"])
        self.assertEqual((shown.meta["rows"], shown.meta["cut"]), ([], False))

    def test_a_cut_lineage_keeps_the_closest_tables_and_their_links(self) -> None:
        nodes = [{"id": n, "zone": None, "level": i} for i, n in enumerate("ABC")]
        with mock.patch.object(display, "NODES", 2):
            shown = display.lineage(
                "t", "Sources de A", nodes, [("B", "A", "flux F op 1"), ("C", "B", "")], True
            )
        assert shown.meta
        self.assertEqual(shown.meta["title"], "Sources de A")
        self.assertEqual([n["id"] for n in shown.meta["nodes"]], ["A", "B"])
        self.assertEqual(
            (shown.meta["edges"], shown.meta["cut"]), ([["B", "A", "flux F op 1"]], True)
        )
        self.assertEqual(shown, "t")


class McpTests(unittest.IsolatedAsyncioTestCase):
    async def test_run_select_sends_its_rows_to_the_app_only(self) -> None:
        rows = [(i, f"v{i}", "x" * 300) for i in range(200)]
        with mock.patch.object(client, "fetch", return_value=(["ID", "V", "SQL"], rows)):
            async with Client(mcp) as c:
                tool = next(t for t in await c.list_tools() if t.name == "run_select")
                result = await c.call_tool_mcp("run_select", {"sql": "SELECT 1 FROM DUAL"})
                app = await c.read_resource(display.URI)
        self.assertEqual((tool.meta or {})["ui"]["resourceUri"], display.URI)
        text = result.content[0].text  # type: ignore[union-attr]
        self.assertRegex(text, r"^200 ligne\(s\), les \d+ premiere\(s\)")
        self.assertIn("| 0 | v0 | " + "x" * 200 + "… |", text)  # cellule coupee pour le modele
        self.assertNotIn("v199", text)
        self.assertIsNone(result.structured_content)  # sinon le modele recevrait les lignes
        shown = (result.meta or {})["rows"]
        self.assertEqual((len(shown), shown[199][2]), (200, "x" * 300))  # entieres pour l'app
        self.assertEqual((result.meta or {})["title"], "SELECT 1 FROM DUAL")  # tel qu'execute
        self.assertIn("ui/initialize", app[0].text)  # type: ignore[union-attr]

    async def test_an_error_reaches_the_app_as_text_only(self) -> None:
        async with Client(mcp) as c:
            result = await c.call_tool_mcp("run_select", {"sql": "DROP TABLE t"})
        self.assertTrue(result.content[0].text.startswith("Rejete"))  # type: ignore[union-attr]
        self.assertNotIn("view", result.meta or {})


if __name__ == "__main__":
    unittest.main()
