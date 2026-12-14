"""Regles d'ecriture des outils MCP (voir CLAUDE.md), verifiees sur ce que voit le modele."""

import ast
import importlib
import inspect
import pkgutil
import re
import unittest

from fastmcp import Client

from vivia import tools
from vivia.mcp import TOOLS, mcp

NAME = re.compile(r"^[a-z]+(_[a-z]+)+$")  # verb_object, snake_case
ARG = re.compile(r"^[a-z]+(_[a-z]+)*$")
EXAMPLE = re.compile(r"^Example: (.+)$", re.M)


def tool_modules() -> list[str]:
    """Modules de `vivia.tools` hors paquets : chacun porte un outil, active ou non."""
    found = pkgutil.walk_packages(tools.__path__, "vivia.tools.")
    return [m.name for m in found if not m.ispkg]


class ToolLayoutTests(unittest.TestCase):
    def test_every_module_holds_the_tool_of_the_same_name(self) -> None:
        for name in tool_modules():
            fn = getattr(importlib.import_module(name), name.rsplit(".", 1)[1], None)
            with self.subTest(module=name):
                self.assertTrue(hasattr(fn, "__wrapped__"), "fonction du meme nom, en @tool")

    def test_enabled_tools_are_listed_once_from_their_own_module(self) -> None:
        modules = [fn.__module__ for fn in TOOLS]
        self.assertEqual(len(modules), len(set(modules)))
        for fn in TOOLS:
            with self.subTest(tool=fn.__name__):
                self.assertIn(fn.__module__, tool_modules())
                self.assertEqual(fn.__module__.rsplit(".", 1)[1], fn.__name__)

    def test_every_tool_returns_text(self) -> None:
        for fn in TOOLS:
            with self.subTest(tool=fn.__name__):
                self.assertTrue(issubclass(inspect.signature(fn).return_annotation, str))


class ToolInterfaceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        async with Client(mcp) as client:
            self.tools = await client.list_tools()

    def test_the_enabled_tools_are_exposed_in_their_order(self) -> None:
        self.assertEqual([t.name for t in self.tools], [fn.__name__ for fn in TOOLS])

    def test_names(self) -> None:
        for tool in self.tools:
            with self.subTest(tool=tool.name):
                self.assertRegex(tool.name, NAME)
                for arg in tool.input_schema["properties"]:
                    self.assertRegex(arg, ARG)

    def test_docstring(self) -> None:
        for tool in self.tools:
            doc = tool.description or ""
            first = doc.splitlines()[0] if doc else ""
            with self.subTest(tool=tool.name):
                self.assertTrue(100 <= len(doc) <= 500, f"{len(doc)} caracteres")
                self.assertLessEqual(len(first), 100)
                self.assertTrue(first[:1].isupper() and first.endswith("."), first)

    def test_example_calls_the_tool_with_real_arguments(self) -> None:
        for tool in self.tools:
            with self.subTest(tool=tool.name):
                examples = EXAMPLE.findall(tool.description or "")
                self.assertEqual(len(examples), 1, "une ligne `Example: ...`")
                call = ast.parse(examples[0], mode="eval").body
                assert isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                self.assertEqual(call.func.id, tool.name)
                params = list(tool.input_schema["properties"])
                given = params[: len(call.args)] + [k.arg for k in call.keywords]
                self.assertLessEqual(set(given), set(params))
                self.assertLessEqual(set(tool.input_schema.get("required", [])), set(given))

    def test_arguments_are_described(self) -> None:
        for tool in self.tools:
            for arg, schema in tool.input_schema["properties"].items():
                description = schema.get("description", "")
                with self.subTest(tool=tool.name, arg=arg):
                    self.assertTrue(20 <= len(description) <= 200, f"{len(description)} car.")
                    types = {schema.get("type")} | {s.get("type") for s in schema.get("anyOf", [])}
                    if "string" in types and "enum" not in str(schema):
                        self.assertIn("(e.g. ", description)  # une valeur d'exemple


if __name__ == "__main__":
    unittest.main()
