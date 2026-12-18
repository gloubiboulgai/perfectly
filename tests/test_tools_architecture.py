"""Regles d'ecriture des outils MCP (voir CLAUDE.md), verifiees sur ce que voit le modele."""

import ast
import importlib
import inspect
import pkgutil
import re
import unittest
from pathlib import Path

from fastmcp import Client

from vivia import tools
from vivia.bench import harness
from vivia.mcp import mcp
from vivia.mcp_v2 import mcp as mcp_v2

NAME = re.compile(r"^[a-z]+(_[a-z]+)+$")  # verb_object, snake_case
ARG = re.compile(r"^[a-z]+(_[a-z]+)*$")
EXAMPLE = re.compile(r"^Example: (.+)$", re.M)
OPEN_WEBUI_TOOLS = {"view_skill", "read_skill_file", "delegate_task"}  # outils integres


def tool_modules() -> list[str]:
    """Modules de `vivia.tools` hors paquets : chacun doit porter exactement un outil."""
    found = pkgutil.walk_packages(tools.__path__, "vivia.tools.")
    return [m.name for m in found if not m.ispkg]


class ToolLayoutTests(unittest.TestCase):
    def test_every_module_holds_the_tool_of_the_same_name(self) -> None:
        names = {fn.__name__: fn.__module__ for fn in tools.TOOLS}
        for module in tool_modules():
            importlib.import_module(module)
            with self.subTest(module=module):
                self.assertEqual(names.get(module.rsplit(".", 1)[1]), module)
        self.assertEqual(len(names), len(tool_modules()))

    def test_every_tool_returns_text(self) -> None:
        for fn in tools.TOOLS:
            with self.subTest(tool=fn.__name__):
                self.assertTrue(issubclass(inspect.signature(fn).return_annotation, str))


class ToolInterfaceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        async with Client(mcp) as client:
            self.tools = await client.list_tools()

    async def test_the_v2_server_exposes_the_same_tools(self) -> None:
        async with Client(mcp_v2) as client:
            v2 = await client.list_tools()
        self.assertEqual(
            [(t.name, t.description, t.input_schema) for t in v2],
            [(t.name, t.description, t.input_schema) for t in self.tools],
        )

    def test_all_tools_are_exposed(self) -> None:
        self.assertEqual({t.name for t in self.tools}, {fn.__name__ for fn in tools.TOOLS})

    def test_prompts_and_skills_name_real_tools_and_skills(self) -> None:
        exposed = {t.name for t in self.tools} | OPEN_WEBUI_TOOLS
        declared = {s["id"] for s in harness.skills(harness.declared()).values()}
        texts = [
            *Path("src/openwebui/prompts").glob("*.md"),
            *Path("src/openwebui/skills").glob("*/SKILL.md"),
        ]
        for path in texts:
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=path.as_posix()):
                self.assertLessEqual(set(re.findall(r"`([a-z]+(?:_[a-z]+)+)[`(]", text)), exposed)
                self.assertLessEqual(set(re.findall(r"`([a-z]+-[a-z]+)`", text)), declared)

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
