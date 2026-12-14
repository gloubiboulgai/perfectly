"""Profil par echantillon : requetes et texte, avec `client.fetch` simule."""

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import oracledb

from tests.test_documentation_tools import chain, operation
from vivia import documentation
from vivia.oracle import client, framework
from vivia.oracle import profile as prof
from vivia.oracle.identifiers import ObjectName
from vivia.tools.explore import describe_table as fmt

COLUMNS = (
    ("ID", "NUMBER"),
    ("CD_STATUT", "VARCHAR2"),
    ("DT_FIN", "DATE"),
    ("NOTE", "CLOB"),
)


def table(n: int) -> list[tuple]:
    """`n` lignes (ID, CD_STATUT, DT_FIN) ; sur 2000 : A 1640, C 300, S 20, NULL 40 et 1420
    fins de validite au 9999-12-31."""
    statut = ["A"] * 1640 + ["C"] * 300 + ["S"] * 20 + [None] * 40
    return [
        (i + 1, statut[i % 2000],
         datetime(9999, 12, 31) if i % 2000 < 1420 else datetime(2019, 1, 1))
        for i in range(n)
    ]  # fmt: skip


class Oracle:
    """Repond selon la requete et garde celles qu'on lui a posees."""

    def __init__(
        self, sample_rows: int = 2000, no_sample: bool = False, first_rows: int = 5000
    ) -> None:
        self.sql, self.sample_rows, self.no_sample = [], sample_rows, no_sample
        self.first_rows = first_rows

    def __call__(
        self,
        sql: str,
        params: dict | None = None,
        max_rows: int = 0,
        max_seconds: float | None = None,
    ) -> tuple[list, list]:
        self.sql.append(sql)
        if self.no_sample and "SAMPLE" in sql:
            raise oracledb.DatabaseError("ORA-01446")
        rows = self.sample_rows if "SAMPLE" in sql else self.first_rows
        return [], table(min(rows, max_rows))


class ProfileTests(unittest.TestCase):
    def run_profile(
        self, sample_rows: int = 2000, no_sample: bool = False, first_rows: int = 5000
    ) -> tuple[dict, Oracle]:
        oracle = Oracle(sample_rows, no_sample, first_rows)
        with mock.patch.object(client, "fetch", oracle):
            result = prof.profile("SDETRG", "P_TIERS", COLUMNS)
        assert result is not None
        return result, oracle

    def test_a_single_query_reads_the_sample_without_the_lobs(self) -> None:
        result, oracle = self.run_profile()
        self.assertEqual(len(oracle.sql), 1)  # ni COUNT(*) de la table, ni requete par mesure
        self.assertEqual(
            oracle.sql[0],
            'SELECT "ID", "CD_STATUT", "DT_FIN" FROM SDETRG.P_TIERS '
            "SAMPLE BLOCK (1) SEED (42) FETCH FIRST 5000 ROWS ONLY",
        )
        self.assertEqual((result["rows"], result["sampled"]), (2000, True))
        # 1 % des blocs : le total est extrapole de l'echantillon.
        self.assertEqual((result["total"], result["total_kind"]), (200_000, "estime"))
        # La valeur NULL n'est pas une valeur frequente : elle a sa propre part de nulls.
        self.assertEqual(
            result["columns"]["CD_STATUT"]["values"], [("A", 1640), ("C", 300), ("S", 20)]
        )
        self.assertEqual(result["columns"]["ID"]["values"], [])  # 2000 valeurs : pas un code
        self.assertNotIn("NOTE", result["columns"])

    def test_a_too_small_sample_falls_back_to_the_first_rows_which_are_then_the_whole_table(
        self,
    ) -> None:
        result, oracle = self.run_profile(sample_rows=50, first_rows=3000)
        self.assertFalse(result["sampled"])
        self.assertNotIn("SAMPLE", oracle.sql[1])
        self.assertIn("FETCH FIRST 5000 ROWS ONLY", oracle.sql[1])
        # Moins de 5000 lignes lues : c'est toute la table, comptee sans requete de plus.
        self.assertEqual((result["total"], result["total_kind"]), (3000, "exact"))

    def test_a_capped_read_gives_a_minimum(self) -> None:
        sampled, _ = self.run_profile(sample_rows=prof.MAX_ROWS)
        self.assertEqual((sampled["total"], sampled["total_kind"]), (500_000, "minimum"))
        first, _ = self.run_profile(no_sample=True, first_rows=prof.MAX_ROWS)
        self.assertEqual((first["total"], first["total_kind"]), (prof.MAX_ROWS, "minimum"))

    def test_a_view_that_refuses_sample_falls_back_too(self) -> None:
        result, _ = self.run_profile(no_sample=True)
        self.assertFalse(result["sampled"])

    def test_an_empty_object_has_empty_columns(self) -> None:
        result, _ = self.run_profile(sample_rows=0, first_rows=0)
        self.assertEqual((result["rows"], result["total"]), (0, 0))
        self.assertEqual(result["columns"]["ID"]["non_null"], 0)

    def test_a_table_with_only_lob_columns_has_no_profile(self) -> None:
        self.assertIsNone(prof.profile("S", "T", (("NOTE", "CLOB"),)))


class TextTests(unittest.TestCase):
    def setUp(self) -> None:
        with mock.patch.object(client, "fetch", Oracle()):
            result = prof.profile("SDETRG", "P_TIERS", COLUMNS)
        assert result is not None
        self.result = result

    def line(self, column: str) -> str:
        return fmt.profile_text(self.result["columns"][column], self.result["rows"])

    def test_volume_says_what_the_total_and_the_profile_are_based_on(self) -> None:
        base = {"rows": 2000, "sampled": True, "total": 1_500_000, "total_kind": "exact"}
        self.assertIn("Lignes : 1 500 000.", fmt.volume_text(base))
        self.assertIn("~1 500 000 (estimation)", fmt.volume_text(base | {"total_kind": "estime"}))
        self.assertIn("au moins 1 500 000", fmt.volume_text(base | {"total_kind": "minimum"}))
        first = base | {"sampled": False, "rows": prof.MAX_ROWS}
        self.assertIn("les 5 000 premieres lignes (non aleatoire)", fmt.volume_text(first))
        whole = base | {"sampled": False, "rows": 40, "total": 40}
        self.assertIn("calcule sur toutes les lignes", fmt.volume_text(whole))

    def test_candidate_key(self) -> None:
        self.assertEqual(self.line("ID"), "0 % null, unique sur l'echantillon, min 1, max 2000")

    def test_code_column_lists_its_frequent_values(self) -> None:
        self.assertEqual(self.line("CD_STATUT"), "2 % null, 3 valeurs : A 82 %, C 15 %, S 1 %")

    def test_date_with_a_sentinel_end_date(self) -> None:
        self.assertIn(
            "min 2019-01-01, max 9999-12-31, 71 % a 9999-12-31 (sentinelle)", self.line("DT_FIN")
        )

    def test_empty_and_constant_columns(self) -> None:
        empty = {"kind": "text", "non_null": 0, "distinct": 0, "values": []}
        self.assertEqual(fmt.profile_text(empty, 100), "vide (100 % null)")
        const = {"kind": "text", "non_null": 100, "distinct": 1, "min": "X", "values": []}
        self.assertEqual(fmt.profile_text(const, 100), "constante : X")

    def test_sentinel_text_value_is_flagged(self) -> None:
        s = {"kind": "text", "non_null": 100, "distinct": 2, "values": [("A", 60), ("N/A", 40)]}
        self.assertIn("N/A (sentinelle) 40 %", fmt.profile_text(s, 100))

    def test_report_puts_the_profile_next_to_each_column_and_explains_a_missing_one(self) -> None:
        obj = ObjectName("SDETRG", "P_TIERS")
        cols = [("ID", "NUMBER", "N", None), ("NOTE", "CLOB", "Y", None)]
        report = fmt.report(obj, cols, [], [], None, self.result)
        self.assertIn(
            "Lignes : ~200 000 (estimation). Profil calcule sur un echantillon aleatoire de "
            "2 000 lignes.",
            report,
        )
        self.assertNotIn("blocs", report)
        self.assertIn("| colonne | type | null | commentaire | profil |", report)
        self.assertRegex(report, r"\| `ID` \| NUMBER \| non \|  \| 0 % null, unique")
        self.assertIn("| `NOTE` | CLOB | oui |  |  |", report)  # LOB : pas de profil
        failed = fmt.report(obj, cols, [], [], None, "Profil non calcule (ORA-00942).")
        self.assertIn("Profil non calcule (ORA-00942).", failed)
        self.assertIn("| colonne | type | null | commentaire |", failed)  # sans profil
        self.assertNotIn("profil |", failed)

    def test_the_index_of_the_primary_key_is_not_repeated(self) -> None:
        obj = ObjectName("SDETRG", "P_TIERS")
        uniques = [("SYS_C0012345", "ID"), ("UK_CODE", "CODE"), ("UK_CODE", "PAYS")]
        keys = fmt.report(obj, [("ID", "NUMBER", "N", None)], [("ID",)], uniques, None)
        self.assertIn("Cle primaire : ID\nIndex unique `UK_CODE` : CODE, PAYS", keys)
        self.assertNotIn("SYS_C", keys)

    def test_report_lists_the_operations_writing_the_table_or_says_there_are_none(self) -> None:
        obj = ObjectName("SDETRG", "P_TIERS")
        cols = [("ID", "NUMBER", "N", None)]
        writers = [("SDE_LOAD", "P_TIERS", "1, 3"), ("SDE_LOAD", "P_TIERS_HISTO", "1")]
        written = fmt.report(obj, cols, [], [], None, None, writers)
        self.assertIn("### Alimentee par", written)
        self.assertIn("| SDE_LOAD | P_TIERS | 1, 3 |\n| SDE_LOAD | P_TIERS_HISTO | 1 |", written)
        self.assertIn("describe_operation(flow, operation_nr, chain)", written)
        none = fmt.report(obj, cols, [], [], None, None, [])
        self.assertIn("Aucune operation du framework n'ecrit cette table.", none)
        failed = fmt.report(obj, cols, [], [], None, None, "Operations non lues (ORA-00942).")
        self.assertIn("### Alimentee par\nOperations non lues (ORA-00942).", failed)


class WritersTests(unittest.TestCase):
    def setUp(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.views_missing = False

        def fetch(sql: str, params: dict | None = None, **kwargs: object) -> tuple[list, list]:
            self.calls.append((sql, params or {}))
            if sql == framework.VIEW_COLUMNS:
                if self.views_missing:
                    return [], []
                return [], [(c.strip().upper(),) for c in framework.OPERATION_COLUMNS.split(",")]
            if sql == fmt.COLUMNS:
                return [], [("ID", "NUMBER", "N", None)]
            if "target_table = :base" in sql:
                return [], [("SDE_LOAD", "P_TIERS", "1, 3")]
            return [], []

        framework.columns_of.cache_clear()
        self.addCleanup(framework.columns_of.cache_clear)  # ne pas garder les colonnes simulees
        for patcher in (
            mock.patch.object(client, "fetch", fetch),
            mock.patch.object(fmt, "resolve", lambda _: ObjectName("SDEINT", "V_P_TIERS$C")),
            mock.patch.object(fmt, "profile_of_the_day", return_value=None),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_view_shows_the_operations_writing_its_table_in_its_zone(self) -> None:
        result = fmt.describe_table("SDEINT.V_P_TIERS$C")
        self.assertIn("| SDE_LOAD | P_TIERS | 1, 3 |", result)
        sql, params = self.calls[-1]
        self.assertIn("validity_end_date > SYSDATE", sql)
        self.assertIn("GROUP BY chain_name, flow_name", sql)  # une ligne par flux
        self.assertEqual(params, {"base": "P_TIERS", "zone": "SDE%"})

    def test_unreadable_framework_views_do_not_break_the_description(self) -> None:
        self.views_missing = True
        result = fmt.describe_table("SDEINT.V_P_TIERS$C")
        self.assertIn("| `ID` | NUMBER |", result)
        self.assertIn("Operations non lues (vue SQMINT.V_M_OPERATION_ALL introuvable", result)

    def docs(self, *chains: dict) -> None:
        """La documentation des chaines, ecrite dans un dossier temporaire."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for doc in chains:
            path = Path(folder.name) / f"{doc['chain_name']}.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
        patcher = mock.patch.object(documentation, "DOCS", Path(folder.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_documentation_of_the_operations_writing_the_table_is_shown(self) -> None:
        # Les flux sont ceux qu'Oracle donne (SDE_LOAD.P_TIERS) : la cible, sans schema dans la
        # doc, ne suffit pas a distinguer P_TIERS d'une autre zone (SDA_LOAD).
        tiers = operation(1, "P_TIERS", [], "Historise.") | {
            "table_description": "Un tiers par jour.",
            "columns_description": {"ID": "Identifiant du tiers", "HORS_TABLE": "Retiree"},
        }
        purge = operation(3, "p_tiers", [], "Purge.") | {
            "table_description": "Un tiers par jour.",  # deja dit par l'op 1 : une fois
            "columns_description": {"id": "Seconde description"},
        }
        archive = operation(2, "P_TIERS_HISTO", [], "Archive.") | {"table_description": "Archive"}
        sda = operation(1, "P_TIERS", [], "Charge.") | {"table_description": "Zone SDA"}
        self.docs(
            chain("SDE_LOAD", P_TIERS={"operation_docs": [tiers, archive, purge]}),
            chain("SDA_LOAD", P_TIERS={"operation_docs": [sda]}),
        )
        result = fmt.describe_table("SDEINT.V_P_TIERS$C")
        self.assertIn(
            "## SDEINT.V_P_TIERS$C\n\n### Documentation (resume du SQL des operations, a verifier)"
            "\n- Un tiers par jour. (SDE_LOAD.P_TIERS op 1)\n\n### Colonnes",
            result,
        )
        self.assertIn("| colonne | type | null | commentaire | documentation |", result)
        self.assertIn("| `ID` | NUMBER | non |  | Identifiant du tiers |", result)
        for other in ("Archive", "Zone SDA", "Seconde description", "Retiree"):
            self.assertNotIn(other, result)

    def test_missing_documentation_is_said_without_breaking_the_description(self) -> None:
        self.docs()
        result = fmt.describe_table("SDEINT.V_P_TIERS$C")
        self.assertIn("### Documentation\nDocumentation absente : deposer les", result)
        self.assertIn("| colonne | type | null | commentaire |\n", result)  # sans documentation
        self.assertIn("| SDE_LOAD | P_TIERS | 1, 3 |", result)
