"""Glossaire (sans base) ; distinct_values et get_dependencies (avec base,
contre `docker/oracle-test` apres recreation du conteneur : TRAC_DATA a change de forme).
"""

import unittest

from tests.oracle_env import require_oracle
from vivia.tools.explore.get_dependencies import get_dependencies
from vivia.tools.explore.list_distinct_values import list_distinct_values
from vivia.tools.explore.lookup_glossary import lookup_glossary


class GlossaryTests(unittest.TestCase):
    def test_zone_definition(self) -> None:
        self.assertIn("sources applicatives", lookup_glossary(["SDA"]))

    def test_lookup_is_case_insensitive(self) -> None:
        self.assertIn("staging", lookup_glossary(["stg"]))

    def test_several_terms_in_one_call(self) -> None:
        result = lookup_glossary(["ID_TIERS", "DT_MAJ"])
        self.assertIn("identifiant technique", result)
        self.assertIn("derniere mise a jour", result)

    def test_a_schema_gives_its_zone_and_its_type(self) -> None:
        result = lookup_glossary(["DMDTRG"])
        self.assertIn("data marts", result)
        self.assertIn("target", result)

    def test_terms_found_inside_a_whole_sql_statement(self) -> None:
        result = lookup_glossary(["SELECT id_tiers FROM DMDTRG.D_TIERS WHERE dt_maj > SYSDATE"])
        self.assertIn("client ou partie prenante", result)

    def test_short_input_lists_what_has_no_definition(self) -> None:
        self.assertIn("Sans definition : NOPE", lookup_glossary(["TIERS", "NOPE"]))

    def test_nothing_found(self) -> None:
        self.assertIn("Aucun terme", lookup_glossary(["ZZZZ_RIEN"]))


class SemanticLayerOracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        require_oracle()

    def test_distinct_values_on_a_known_column(self) -> None:
        result = list_distinct_values("SDATRG.MOUVEMENT", "devise")
        self.assertIn("EUR", result)

    def test_distinct_values_unknown_table_gives_actionable_error(self) -> None:
        result = list_distinct_values("NOPE_TABLE_XYZ", "col")
        self.assertIn("Erreur", result)

    def test_get_dependencies_lists_every_current_source_with_its_zone(self) -> None:
        # F_OPERATION a deux sources en cours et une source perimee (voir docker/oracle-test).
        result = get_dependencies("F_OPERATION")
        self.assertIn("- `P_FLUX` (SDE)", result)
        self.assertIn("- `P_TIERS` (SDE)", result)
        self.assertNotIn("P_ANCIEN", result)

    def test_get_dependencies_of_a_staging_flux_reads_its_sources_only(self) -> None:
        self.assertIn("- `P_FLUX` (SDE)", get_dependencies("STG_FLUX"))

    def test_get_dependencies_on_a_root_table_is_empty(self) -> None:
        result = get_dependencies("TIERS")
        self.assertIn("Aucune source", result)


if __name__ == "__main__":
    unittest.main()
