"""Outils d'operations et lignage recursif, sans base : `client.fetch` est simule."""

import importlib
import pkgutil
import re
import unittest
from unittest import mock

from vivia.display import Display
from vivia.oracle import client, framework
from vivia.tools.explore.get_dependencies import get_dependencies
from vivia.tools.explore.get_operation import get_operation
from vivia.tools.explore.list_operations import list_operations
from vivia.tools.explore.search_sql import search_sql

SQL = "SELECT ID_TIERS,\n  NVL(SEGMENT, 'X') SEGMENT\nFROM SDAINT.V_TIERS"
OP = ("SDE_LOAD", "P_TIERS", 1, "Alimente P_TIERS", "SDETRG.P_TIERS")
# (zone de la source, source, zone de la cible, cible, chaine) : un losange (P_TIERS par deux
# chemins), une table qui se relit (W_AGG), un cycle (TIERS <-> REF), un doublon, et D_OPE jamais
# source.
TRAC = [
    ("SDE", "P_TIERS", "DMD", "F_OPE", "DMD_LOAD"),
    ("SDE", "W_AGG", "DMD", "F_OPE", "DMD_LOAD"),
    ("SDA", "COMPTE", "DMD", "F_OPE", "DMD_LOAD"),
    ("SDE", "P_TIERS", "SDE", "W_AGG", "SDE_LOAD"),
    ("SDE", "W_AGG", "SDE", "W_AGG", "SDE_LOAD"),
    ("SDA", "TIERS", "SDE", "P_TIERS", "SDE_LOAD"),
    ("SDA", "REF", "SDA", "TIERS", "SDA_LOAD"),
    ("SDA", "TIERS", "SDA", "REF", "SDA_LOAD"),
    ("SDA", "TIERS", "SDE", "P_TIERS", "SDE_LOAD"),
    ("DMD", "F_OPE", "DMD", "D_OPE", "DMD_LOAD"),
]


REAL_COLUMNS = {  # colonnes des vues du framework en prod
    "V_M_OPERATION_ALL": [
        "CHAIN_NAME", "FLOW_NAME", "OPERATION_NR", "OPERATION", "OPERATION_DESCRIPTION",
        "TARGET_SCHEMA", "TARGET_TABLE", "VALIDITY_END_DATE", "INSTRUCTION",
    ],
    "V_M_TRAC_DATA_ALL": [  # pas de VALIDITY_END_DATE
        "CHAIN_NAME", "SOURCE_APPLICATION_CODE", "SOURCE_NAME", "TARGET_TYPE",
        "TARGET_APPLICATION_CODE", "TARGET_NAME",
    ],
}  # fmt: skip


class OperationToolsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.calls = []

        def fetch(
            sql: str,
            params: dict | None = None,
            max_rows: int = 0,
            max_seconds: float | None = None,
        ) -> tuple[list, list]:
            params = params or {}
            self.calls.append((sql, params))
            if sql == framework.VIEW_COLUMNS:
                return [], [(c,) for c in REAL_COLUMNS[params["name"]]]
            if "source_application_code" in sql:
                return [], TRAC
            last = 3 if "REGEXP_COUNT" in sql else SQL
            return [], [(*OP, last)]

        framework.columns_of.cache_clear()
        self.addCleanup(framework.columns_of.cache_clear)  # ne pas garder les colonnes simulees
        patcher = mock.patch.object(client, "fetch", fetch)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_get_operation_returns_the_full_sql_and_filters_by_number_and_chain(self) -> None:
        result = get_operation("p_tiers", operation_nr=1, chain="sde_load")
        self.assertIn(SQL, result)
        self.assertIn("SDE_LOAD.P_TIERS op 1 -> `SDETRG.P_TIERS`", result)
        sql, params = self.calls[-1]
        self.assertIn("operation_nr = :nr AND chain_name = :chain", sql)
        self.assertEqual(params, {"flow": "P_TIERS", "nr": 1, "chain": "SDE_LOAD"})

    def test_only_versions_still_valid_are_read(self) -> None:
        get_operation("P_TIERS")
        sql = self.calls[-1][0]
        self.assertIn("WHERE validity_end_date > SYSDATE AND flow_name = :flow", sql)
        self.assertIn("operation, validity_end_date FROM SQMINT.V_M_OPERATION_ALL)", sql)

    def test_search_in_sql_shows_numbered_matching_lines(self) -> None:
        result = search_sql("nvl(")
        self.assertIn("l.2 : `NVL(SEGMENT, 'X') SEGMENT`", result)
        sql, params = self.calls[-1]
        self.assertIn("AND UPPER(operation) LIKE :needle", sql)
        self.assertNotIn("flow_name) LIKE", sql)  # le nom et la description : find_operations
        self.assertEqual(params, {"needle": "%NVL(%"})

    def test_list_operations_counts_sql_lines_without_fetching_the_sql(self) -> None:
        result = list_operations("sde_load", "p_tiers")
        self.assertIn("| SDE_LOAD | P_TIERS | 1 | Alimente P_TIERS | SDETRG.P_TIERS | 3 |", result)
        sql, params = self.calls[-1]
        self.assertIn("chain_name = :chain AND flow_name = :flow", sql)
        self.assertEqual(params, {"chain": "SDE_LOAD", "flow": "P_TIERS"})

    def test_list_operations_of_a_whole_chain_when_no_flux_is_given(self) -> None:
        list_operations("SDE_LOAD")
        sql, params = self.calls[-1]
        self.assertNotIn("flux = :flow", sql)
        self.assertEqual(params, {"chain": "SDE_LOAD"})

    def test_dependencies_climb_the_whole_lineage_once_per_table(self) -> None:
        result = get_dependencies("f_ope")
        assert isinstance(result, Display) and result.meta  # pas une erreur
        self.assertEqual(
            result.splitlines()[:5],
            [
                "## Sources de F_OPE selon V_M_TRAC_DATA : 5 tables sur 3 niveau(x), "
                "lignage complet",
                "",
                "Origines (1) : `COMPTE` (SDA)",  # TIERS et REF se lisent : ni l'une ni l'autre
                "",
                "- Niveau 1 (3) : `COMPTE` (SDA), `P_TIERS` (SDE), `W_AGG` (SDE)",
            ],
        )
        self.assertIn("- Niveau 2 (1) : `TIERS` (SDA)", result)  # P_TIERS vu au niveau 1
        self.assertIn("- Niveau 3 (1) : `REF` (SDA)", result)
        self.assertNotIn("D_OPE", result)
        self.assertEqual(result.meta["title"], "Sources de F_OPE selon V_M_TRAC_DATA")
        nodes = {n["id"]: n for n in result.meta["nodes"]}
        self.assertEqual(nodes["F_OPE"], {"id": "F_OPE", "zone": "DMD", "level": 0})
        links = [e[:2] for e in result.meta["edges"]]
        # au survol : le flux (nom de la table chargee) et sa chaine
        self.assertIn(["P_TIERS", "F_OPE", "flux F_OPE (chaine DMD_LOAD)"], result.meta["edges"])
        self.assertEqual(len(links), len({tuple(e) for e in links}))  # doublon retire
        self.assertIn(["W_AGG", "W_AGG"], links)  # se relit : garde pour l'app
        self.assertIn(["REF", "TIERS"], links)
        self.assertIn(["TIERS", "REF"], links)

    def test_dependencies_down_reach_the_last_tables(self) -> None:
        result = get_dependencies("TIERS", direction="down")
        self.assertIn("Tables finales (1) : `D_OPE` (DMD)", result)  # jamais source
        self.assertIn("- Niveau 1 (2) : `P_TIERS` (SDE), `REF` (SDA)", result)

    def test_dependencies_are_one_select_without_validity_filter(self) -> None:
        get_dependencies("F_OPE")
        reads = [sql for sql, _ in self.calls if "source_name" in sql]
        self.assertEqual(len(reads), 1)
        self.assertNotIn("validity_end_date", reads[0])  # absente de V_M_TRAC_DATA_ALL

    def test_a_long_lineage_is_cut_for_the_model_only(self) -> None:
        with mock.patch("vivia.lineage.tables.MAX_CHARS", 180):
            result = get_dependencies("F_OPE")
        assert isinstance(result, Display) and result.meta
        self.assertIn("resume par chaine", result)  # plusieurs chaines : un resume, pas une coupe
        self.assertIn("| DMD_LOAD | 1 | 3 |", result)
        self.assertIn("| SDA_LOAD | 2 | 2 |", result)
        self.assertEqual(len(result.meta["nodes"]), 6)  # l'utilisateur voit tout
        with mock.patch("vivia.lineage.tables.MAX_CHARS", 180):
            zoomed = get_dependencies("F_OPE", zoom="dmd_load")
        self.assertIn("non detailles ici", zoomed)  # une seule chaine : coupee

    def test_a_zoom_keeps_the_links_of_one_chain_at_their_level(self) -> None:
        result = get_dependencies("F_OPE", zoom="SDE_LOAD")
        assert isinstance(result, Display) and result.meta
        self.assertIn("selon V_M_TRAC_DATA, zoom SDE_LOAD : 3 tables", result)
        self.assertIn("- Niveau 2 (1) : `TIERS` (SDA)", result)  # P_TIERS <- TIERS : niveau 2
        self.assertNotIn("COMPTE", result)  # charge par DMD_LOAD
        chains = {op for *_, op in result.meta["edges"]}
        self.assertTrue(all("chaine SDE_LOAD" in op for op in chains))
        unknown = get_dependencies("F_OPE", zoom="X_LOAD")
        self.assertIn("Chaines : DMD_LOAD, SDA_LOAD, SDE_LOAD", unknown)

    def test_a_table_without_source_says_so(self) -> None:
        self.assertEqual(
            get_dependencies("RACINE"), "Aucune source pour RACINE selon V_M_TRAC_DATA."
        )

    def test_dependencies_are_read_from_the_view_of_all_schemas(self) -> None:
        get_dependencies("F_OPE")
        self.assertIn("FROM SQMINT.V_M_TRAC_DATA_ALL)", self.calls[-1][0])


class OperationSizeTests(unittest.TestCase):
    def test_long_flux_is_refused_and_long_single_operation_is_truncated(self) -> None:
        from vivia.tools.explore import get_operation as op

        big = "x" * 150_000
        two = [(*OP, big), ("SDE_LOAD", "P_TIERS", 2, None, "SDETRG.P_TIERS", big)]
        refused = op._report("P_TIERS", two)
        self.assertIn("rappeler get_operation avec `operation_nr`", refused)
        self.assertIn("- op 2 : 150,000 caracteres", refused)
        self.assertLess(len(refused), 1000)

        cut = op._report("P_TIERS", [(*OP, "y" * 300_000)])
        self.assertTrue(cut.startswith("ATTENTION : SQL tronque"))
        self.assertLess(len(cut), op.MAX_SQL_CHARS + 200)


class BindNamesTests(unittest.TestCase):
    # Oracle refuse un mot reserve comme nom de bind : ORA-01745 (ex. `:view`, `:table`).
    RESERVED = frozenset(
        [
            "ACCESS",
            "ADD",
            "ALL",
            "ALTER",
            "AND",
            "ANY",
            "AS",
            "ASC",
            "AUDIT",
            "BETWEEN",
            "BY",
            "CHAR",
            "CHECK",
            "CLUSTER",
            "COLUMN",
            "COMMENT",
            "COMPRESS",
            "CONNECT",
            "CREATE",
            "CURRENT",
            "DATE",
            "DECIMAL",
            "DEFAULT",
            "DELETE",
            "DESC",
            "DISTINCT",
            "DROP",
            "ELSE",
            "EXCLUSIVE",
            "EXISTS",
            "FILE",
            "FLOAT",
            "FOR",
            "FROM",
            "GRANT",
            "GROUP",
            "HAVING",
            "IDENTIFIED",
            "IMMEDIATE",
            "IN",
            "INCREMENT",
            "INDEX",
            "INITIAL",
            "INSERT",
            "INTEGER",
            "INTERSECT",
            "INTO",
            "IS",
            "LEVEL",
            "LIKE",
            "LOCK",
            "LONG",
            "MAXEXTENTS",
            "MINUS",
            "MODE",
            "MODIFY",
            "NOAUDIT",
            "NOCOMPRESS",
            "NOT",
            "NOWAIT",
            "NULL",
            "NUMBER",
            "OF",
            "OFFLINE",
            "ON",
            "ONLINE",
            "OPTION",
            "OR",
            "ORDER",
            "PCTFREE",
            "PRIOR",
            "PUBLIC",
            "RAW",
            "RENAME",
            "RESOURCE",
            "REVOKE",
            "ROW",
            "ROWID",
            "ROWNUM",
            "ROWS",
            "SELECT",
            "SESSION",
            "SET",
            "SHARE",
            "SIZE",
            "SMALLINT",
            "START",
            "SUCCESSFUL",
            "SYNONYM",
            "SYSDATE",
            "TABLE",
            "THEN",
            "TO",
            "TRIGGER",
            "UID",
            "UNION",
            "UNIQUE",
            "UPDATE",
            "USER",
            "VALIDATE",
            "VALUES",
            "VARCHAR",
            "VARCHAR2",
            "VIEW",
            "WHENEVER",
            "WHERE",
            "WITH",
        ]
    )

    def test_no_query_binds_a_reserved_word(self) -> None:
        from vivia import tools
        from vivia.oracle import identifiers
        from vivia.retrodoc import sql as retrodoc_sql

        tool_modules = [
            importlib.import_module(m.name)
            for m in pkgutil.walk_packages(tools.__path__, "vivia.tools.")
        ]
        found = set()
        for module in (*tool_modules, identifiers, retrodoc_sql):
            for name, text in vars(module).items():
                if isinstance(text, str) and name.isupper():
                    found |= {(name, b) for b in re.findall(r"(?<![:\w]):([A-Za-z_]\w*)", text)}
        bad = sorted(n for n, bind in found if bind.upper() in self.RESERVED)
        self.assertEqual(bad, [])


class FrameworkColumnsTests(unittest.TestCase):
    def setUp(self) -> None:
        framework.columns_of.cache_clear()
        self.addCleanup(framework.columns_of.cache_clear)

    def test_a_missing_column_is_named_with_the_real_columns(self) -> None:
        rows = [("FLOW_NAME",), ("OPERATION_NR",), ("OPERATION",)]
        with (
            mock.patch.object(client, "fetch", lambda sql, params=None: ([], rows)),
            self.assertRaises(LookupError) as ctx,
        ):
            framework.select("SQMINT.V_X", "chain_name, operation_nr")
        message = str(ctx.exception)
        self.assertIn("SQMINT.V_X : colonne(s) chain_name absente(s)", message)
        self.assertIn("Colonnes reelles : FLOW_NAME, OPERATION_NR, OPERATION", message)

    def test_an_unknown_view_says_so(self) -> None:
        with (
            mock.patch.object(client, "fetch", lambda sql, params=None: ([], [])),
            self.assertRaises(LookupError) as ctx,
        ):
            framework.select("SQMINT.V_X", "chain_name")
        self.assertIn("vue SQMINT.V_X introuvable", str(ctx.exception))
