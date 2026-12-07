"""Optimisation de flux : garde-fou du bac a sable, redirection, gabarits, execution, comparaison.

Sans base : une fausse connexion garde chaque instruction. L'integration tourne contre
`docker/oracle-test` (compte SANDBOX), sautee si la base n'est pas la.
"""

import re
import unittest
from collections.abc import Callable
from datetime import date
from types import SimpleNamespace
from typing import cast
from unittest import mock

import oracledb

from tests.oracle_env import require_oracle
from vivia import optimize
from vivia.oracle.sql_guard import RejectedSQL
from vivia.settings import settings

Answer = Callable[[str, dict], list[tuple]]


class FakeOracle:
    """Connexion du bac a sable sans base : garde chaque instruction ; `answer` donne les lignes
    d'une lecture, ou leve une erreur Oracle."""

    def __init__(self, answer: Answer) -> None:
        self.sql: list[str] = []
        self.answer, self.rows, self.description = answer, [], None

    def cursor(self) -> "FakeOracle":
        return self

    def __enter__(self) -> "FakeOracle":
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def execute(self, sql: str, params: dict) -> None:
        self.sql.append(sql)
        self.description = sql.startswith("SELECT") or None
        self.rows = self.answer(sql, params)

    def fetchall(self) -> list[tuple]:
        return self.rows

    def commit(self) -> None:
        return None


def catalog(tables: tuple = (), views: dict | None = None, fail: tuple = ()) -> Answer:
    """Les tables et vues qui existent ; `fail` : (marqueur, message) d'une erreur Oracle levee
    a l'instruction qui contient le marqueur, a sa position."""

    def answer(sql: str, params: dict) -> list[tuple]:
        if fail and fail[0] in sql:
            error = SimpleNamespace(offset=sql.index(fail[0]), message=fail[1])
            raise oracledb.DatabaseError(error)
        name = f"{params.get('owner')}.{params.get('name')}"
        if sql == optimize.EXISTS:
            return [(int(name in tables),)]
        if sql == optimize.VIEW_TEXT:
            return [((views or {})[name],)] if name in (views or {}) else []
        return []

    return answer


def run(fake: FakeOracle, label: str, ops: list[dict]) -> dict:
    return optimize.execute_flow(cast(oracledb.Connection, fake), label, ops, "20261206")


def op(target: str, sql: str) -> dict:
    schema, _, table = target.partition(".")
    return {"target_schema": schema, "target_table": table, "operation": sql}


class SandboxTestCase(unittest.TestCase):
    def setUp(self) -> None:
        patch = mock.patch.object(optimize.settings, "SANDBOX_USER", "u1")
        patch.start()
        self.addCleanup(patch.stop)


class GuardTests(SandboxTestCase):
    def test_une_lecture_ou_une_ecriture_dans_le_bac_a_sable_passe(self) -> None:
        for sql in (
            "SELECT * FROM SDETRG.P_FLUX",
            "WITH a AS (SELECT 1 x FROM dual) SELECT x FROM a",
            "CREATE TABLE U1.REF$T AS\nSELECT * FROM SDETRG.T WHERE d(+) = 1",
            "insert into u1.ref$t\nWITH a AS (SELECT 1 x FROM dual) SELECT x FROM a",
            "MERGE INTO U1.T t USING SDETRG.S s ON (t.a = s.a) WHEN MATCHED THEN UPDATE SET b = 1",
            "UPDATE U1.T SET a = (SELECT MAX(a) FROM SDETRG.T)",
            "DELETE FROM U1.T WHERE a IN (SELECT a FROM SDETRG.T)",
            "TRUNCATE TABLE U1.T",
            "DROP TABLE IF EXISTS U1.REF$T PURGE",
            "CREATE OR REPLACE VIEW U1.REF$V AS SELECT * FROM SDETRG.T",
        ):
            with self.subTest(sql=sql):
                optimize.ensure_sandbox(sql)

    def test_une_ecriture_hors_du_bac_a_sable_est_refusee(self) -> None:
        for sql in (
            "CREATE TABLE SDETRG.T AS SELECT * FROM U1.T",
            "INSERT INTO SDETRG.T SELECT * FROM U1.T",
            "INSERT INTO T SELECT 1 FROM dual",  # non qualifiee : jamais supposee chez soi
            "MERGE INTO DMDTRG.T t USING U1.S s ON (t.a = s.a) WHEN MATCHED THEN UPDATE SET b = 1",
            "UPDATE SDETRG.T SET a = 1",
            "DELETE FROM SDETRG.T",
            "TRUNCATE TABLE SDETRG.T",
            "DROP TABLE SDETRG.T",
            "DROP VIEW SDEINT.V_T",
            "CREATE OR REPLACE VIEW U2.V AS SELECT 1 x FROM dual",
            'INSERT INTO "u1".T SELECT 1 FROM dual',  # autre schema pour Oracle
        ):
            with self.subTest(sql=sql), self.assertRaisesRegex(RejectedSQL, "hors du bac a sable"):
                optimize.ensure_sandbox(sql)

    def test_pl_sql_autre_ddl_et_instructions_multiples_sont_refuses(self) -> None:
        for sql in (
            "BEGIN DELETE FROM SDETRG.T; END;",
            "CREATE PROCEDURE U1.P AS BEGIN DELETE FROM SDETRG.T; END;",
            "CREATE INDEX U1.I ON SDETRG.T (A)",
            "ALTER SESSION SET CURRENT_SCHEMA = SDETRG",
            "GRANT SELECT ON U1.T TO PUBLIC",
            "INSERT ALL INTO U1.A VALUES (1) INTO SDETRG.B VALUES (2) SELECT * FROM dual",
            "SELECT 1 FROM dual; DROP TABLE SDETRG.T",
            "CALL SDETRG.PURGE()",
        ):
            with self.subTest(sql=sql), self.assertRaises(RejectedSQL):
                optimize.ensure_sandbox(sql)

    def test_sans_compte_de_bac_a_sable_aucune_ecriture_ne_passe(self) -> None:
        with (
            mock.patch.object(optimize.settings, "SANDBOX_USER", ""),
            self.assertRaisesRegex(SystemExit, "SANDBOX_USER"),
        ):
            optimize.ensure_sandbox("INSERT INTO T SELECT 1 FROM dual")


class FlowTextTests(SandboxTestCase):
    def test_seuls_les_noms_ecrits_sont_rediriges_lignes_gardees(self) -> None:
        names = {"SDETRG.P_FLUX": "U1.REF$SDETRG$P_FLUX"}
        sql = (
            "SELECT /*+ PARALLEL(4) */ *\nFROM sdetrg . p_flux f\nJOIN SDETRG.P_FLUX2 g ON 1 = 1\n"
            "JOIN XSDETRG.P_FLUX h ON 1 = 1\nJOIN SDETRG.P_FLUX$C i ON 1 = 1"
        )
        done = optimize.redirect(sql, names)
        self.assertEqual(done.count("U1.REF$SDETRG$P_FLUX "), 1)
        self.assertEqual(done.replace("U1.REF$SDETRG$P_FLUX", "sdetrg . p_flux"), sql)
        self.assertIn("/*+ PARALLEL(4) */", done)

    def test_les_vues_d_interface_d_une_table(self) -> None:
        self.assertEqual(
            optimize.interface_views("SDETRG.P_FLUX"),
            ["SDEINT.V_P_FLUX", "SDEINT.V_P_FLUX$C", "SDEINT.V_P_FLUX$V", "SDEINT.V_P_FLUX$CV"],
        )

    def test_pndate_remplace_et_un_autre_gabarit_est_nomme(self) -> None:
        self.assertEqual(
            optimize.render("d <= '#PNDATE#' OR d = '# pndate #'", "20261206"),
            "d <= '20261206' OR d = '20261206'",
        )
        with self.assertRaisesRegex(ValueError, "#PNMOIS#"):
            optimize.render("SELECT '#PNDATE#', '#PNMOIS#' FROM dual", "20261206")

    def test_la_date_testee_suit_la_frequence(self) -> None:
        cases = [
            ("DAILY", date(2026, 12, 7), "20261206"),
            ("MONTHLY", date(2026, 12, 7), "20261130"),
            ("MONTHLY+10", date(2026, 12, 7), "20261110"),
            ("MONTHLY+10", date(2026, 12, 11), "20261210"),
            ("MONTHLY+10", date(2026, 1, 3), "20251210"),
        ]
        for freq, today, expected in cases:
            self.assertEqual(optimize.pndate(freq, today), expected, (freq, today))
        with self.assertRaisesRegex(SystemExit, "connues DAILY"):
            optimize.pndate("WEEKLY", date(2026, 12, 7))


class ExecutionTests(SandboxTestCase):
    def test_une_cible_rechargee_est_copiee_vide_puis_alimentee(self) -> None:
        fake = FakeOracle(catalog(tables=("DMDTRG.F_OP",)))
        ops = [op("DMDTRG.F_OP", "SELECT a\nFROM SDEINT.V_P_FLUX\nWHERE d <= '#PNDATE#';")]
        result = run(fake, "REF", ops)
        self.assertIsNone(result["erreur"])
        self.assertEqual(len(result["durees"]), 1)
        self.assertIn("DROP TABLE IF EXISTS U1.REF$DMDTRG$F_OP PURGE", fake.sql)
        self.assertIn(
            "CREATE TABLE U1.REF$DMDTRG$F_OP AS SELECT * FROM DMDTRG.F_OP WHERE 1 = 0", fake.sql
        )
        insert = (
            "INSERT INTO U1.REF$DMDTRG$F_OP\nSELECT a\nFROM SDEINT.V_P_FLUX\nWHERE d <= '20261206'"
        )
        self.assertEqual(fake.sql[-1], insert)  # vue non ecrite par le flux : lue en place

    def test_nouvelle_table_cible_incrementale_et_vue_d_une_table_ecrite(self) -> None:
        views = {"SDEINT.V_STG_X": "SELECT * FROM SDESTG.STG_X"}
        fake = FakeOracle(catalog(tables=("DMDTRG.F_OP",), views=views))
        ops = [
            op("SDESTG.STG_X", "SELECT a, b FROM SDATRG.MOUVEMENT"),
            op(
                "DMDTRG.F_OP",
                "MERGE INTO DMDTRG.F_OP t USING SDEINT.V_STG_X s ON (t.a = s.a)\n"
                "WHEN MATCHED THEN UPDATE SET t.b = s.b",
            ),
        ]
        self.assertIsNone(run(fake, "NEW", ops)["erreur"])
        expected = [
            "CREATE TABLE U1.NEW$DMDTRG$F_OP AS SELECT * FROM DMDTRG.F_OP",  # avec ses lignes
            "CREATE OR REPLACE VIEW U1.NEW$SDEINT$V_STG_X AS\nSELECT * FROM U1.NEW$SDESTG$STG_X",
            "CREATE TABLE U1.NEW$SDESTG$STG_X AS\nSELECT a, b FROM SDATRG.MOUVEMENT",
            "MERGE INTO U1.NEW$DMDTRG$F_OP t USING U1.NEW$SDEINT$V_STG_X s ON (t.a = s.a)\n"
            "WHEN MATCHED THEN UPDATE SET t.b = s.b",
        ]
        self.assertEqual([s for s in fake.sql if s in expected], expected)

    def test_une_erreur_oracle_nomme_l_operation_et_sa_ligne(self) -> None:
        fake = FakeOracle(catalog(fail=("ABSENTE", "ORA-00942: table or view does not exist")))
        ops = [
            op("SDESTG.STG_X", "SELECT 1 a FROM dual"),
            op("SDESTG.STG_Y", "SELECT a\n  FROM SDESTG.STG_X\n  JOIN SDATRG.ABSENTE z ON 1 = 1"),
        ]
        result = run(fake, "NEW", ops)
        expected = "operation 2 (SDESTG.STG_Y), ligne 3 : ORA-00942: table or view does not exist"
        self.assertEqual(result["erreur"], expected)
        self.assertEqual(len(result["durees"]), 1)

    def test_un_refus_ou_un_gabarit_inconnu_arrete_son_operation(self) -> None:
        for sql, reason in (
            ("SELECT '#PNMOIS#' FROM dual", "#PNMOIS#"),
            ("DELETE FROM SDETRG.P_FLUX", "hors du bac a sable"),  # cible non declaree
        ):
            fake = FakeOracle(catalog())
            result = run(fake, "NEW", [op("SDESTG.STG_X", sql)])
            self.assertRegex(
                result["erreur"], rf"^operation 1 \(SDESTG.STG_X\) : .*{re.escape(reason)}"
            )

    def test_la_ligne_d_une_erreur_ignore_le_prefixe(self) -> None:
        self.assertEqual(optimize.line_of("INSERT INTO T\nSELECT\nX", "INSERT INTO T\n", 21), 2)
        self.assertIsNone(optimize.line_of("SELECT 1 FROM dual", "", 0))


class CompareTests(SandboxTestCase):
    def test_la_comparaison_est_un_multiensemble_calcule_dans_oracle(self) -> None:
        sql = optimize.diff_sql("U1.REF$T", "U1.NEW$T", ["A", "B"])
        grouped = 'SELECT "A", "B", COUNT(*) VIVIA$N FROM U1.REF$T GROUP BY "A", "B"'
        self.assertIn(grouped, sql)
        self.assertEqual(sql.count("MINUS"), 2)
        optimize.ensure_sandbox(sql)  # une lecture : passe le garde-fou
        self.assertNotIn("GROUP BY", optimize.diff_sql("U1.REF$T", "U1.NEW$T", []))

    def test_une_colonne_absente_ou_un_ecart_est_rapporte(self) -> None:
        cols = {
            "U1.REF$DMDTRG$T": [("A", "NUMBER"), ("DT_MAJ", "DATE"), ("DOC", "CLOB")],
            "U1.NEW$DMDTRG$T": [("A", "NUMBER")],
        }

        def answer(sql: str, params: dict) -> list[tuple]:
            if sql == optimize.COLUMNS:
                return cols[f"{params['owner']}.{params['name']}"]
            return [(10, 12, 1, 3)]

        conn = cast(oracledb.Connection, FakeOracle(answer))
        missing = optimize.compare(conn, "DMDTRG.T", [])
        self.assertEqual(missing["erreur"], "colonne(s) absente(s) : DT_MAJ")
        gap = optimize.compare(conn, "DMDTRG.T", ["DT_MAJ"])  # LOB et colonne ignoree : hors jeu
        self.assertEqual(
            gap, {"table": "DMDTRG.T", "lignes": [10, 12], "absentes": 1, "en_trop": 3}
        )

    def test_tables_finales_et_taille(self) -> None:
        ops = [
            op("SDESTG.STG_X", "SELECT a FROM SDATRG.T"),
            op("DMDTRG.F", "SELECT a FROM SDESTG.STG_X"),
            op("DMDTRG.F", "SELECT   a\n   FROM   SDESTG.STG_X"),
        ]
        self.assertEqual(optimize.finals(ops), ["DMDTRG.F"])
        size = optimize.size(ops)
        self.assertEqual((size["operations"], size["staging"]), (3, 1))
        self.assertEqual(size["noeuds"], 3 * optimize.size(ops[1:2])["noeuds"])  # mise en forme

    def test_le_rapport_au_modele(self) -> None:
        reference = {
            "durees": [40.0, 41.5],
            "taille": {"operations": 4, "staging": 2, "noeuds": 900},
            "ignorees": {"DMDTRG.F": ["DT_MAJ"]},
        }
        failed = optimize._report(
            {"erreur": "operation 2 (X.Y), ligne 3 : ORA-00942"}, reference, 1
        )
        self.assertEqual(
            failed,
            "Essai 1 sur 5. Echec, operation 2 (X.Y), ligne 3 : ORA-00942. "
            "Corriger, puis relancer try_flow.",
        )
        result = {
            "erreur": None,
            "duree": 12.0,
            "tables": [{"table": "DMDTRG.F", "lignes": [10, 10], "absentes": 0, "en_trop": 0}],
            "taille": {"operations": 2, "staging": 0, "noeuds": 400},
        }
        text = optimize._report(result, reference, 2)
        self.assertIn("Resultat identique a la version actuelle.", text)
        self.assertIn("DMDTRG.F.DT_MAJ", text)
        self.assertIn("Duree : 12.0 s (actuelle : 40.0 s, puis 41.5 s).", text)
        self.assertIn("2 operation(s) (actuelle : 4), 0 table(s) de staging (2), 400 noeuds", text)
        result["tables"] = [{"table": "DMDTRG.F", "lignes": [10, 12], "absentes": 1, "en_trop": 3}]
        self.assertIn(
            "- DMDTRG.F : 12 ligne(s) (actuelle : 10), 1 ligne(s) distincte(s) de "
            "l'actuelle absente(s), 3 en trop",
            optimize._report(result, reference, 3),
        )


class SandboxIntegrationTests(unittest.TestCase):
    """Le flux F_OPERATION de la base de test, rejoue dans le schema SANDBOX."""

    @classmethod
    def setUpClass(cls) -> None:
        require_oracle()
        settings.SANDBOX_USER = settings.SANDBOX_USER or "SANDBOX"
        settings.SANDBOX_PASSWORD = settings.SANDBOX_PASSWORD or "Welcome_1"
        try:
            optimize.sandbox().close()
        except oracledb.Error as err:
            raise unittest.SkipTest(f"compte SANDBOX absent, recreer le volume : {err}") from None

    def test_la_version_actuelle_rejouee_est_identique_et_un_filtre_oublie_se_voit(self) -> None:
        chain, ops = optimize.flow("F_OPERATION", None)
        date_ = optimize.pndate(optimize.frequency(chain, "F_OPERATION"), date.today())
        with optimize.sandbox() as conn:
            for label in ("REF", "REF2"):
                self.assertIsNone(optimize.execute_flow(conn, label, ops, date_)["erreur"])
            ignored = {t: optimize.ignored_columns(conn, t) for t in optimize.finals(ops)}
            reference = {"durees": [0.0, 0.0], "taille": optimize.size(ops), "ignorees": ignored}
            replay = optimize.measure(conn, ops, date_, reference)
            scd2 = r"\s+AND T\.DT_FIN = DATE '9999-12-31'"
            forgot = [o | {"operation": re.sub(scd2, "", o["operation"])} for o in ops]
            wrong = optimize.measure(conn, forgot, date_, reference)
        self.assertEqual(ignored, {"DMDTRG.F_OPERATION": []})
        self.assertTrue(all(map(optimize.same, replay["tables"])), replay)
        self.assertGreater(wrong["tables"][0]["en_trop"], 0)  # versions fermees du tiers


if __name__ == "__main__":
    unittest.main()
