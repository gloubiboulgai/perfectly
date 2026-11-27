import pytest

from vivia.oracle.framework import base_name
from vivia.oracle.identifiers import ensure_identifier, parse


def test_parse_splits_schema_and_table() -> None:
    assert parse("dmdtrg.d_tiers") == ("DMDTRG", "D_TIERS")


def test_parse_uppercases_a_bare_name() -> None:
    assert parse("d_tiers") == (None, "D_TIERS")


def test_ensure_identifier_accepts_a_plain_column() -> None:
    assert ensure_identifier("id_tiers") == "ID_TIERS"


def test_ensure_identifier_rejects_a_sql_fragment() -> None:
    with pytest.raises(ValueError, match="invalide"):
        ensure_identifier("id; DROP TABLE x")


@pytest.mark.parametrize(
    "name", ["p_tiers", "V_P_TIERS", "V_P_TIERS$C", "SDEINT.V_P_TIERS$CV", "C0$P_TIERS"]
)
def test_base_name_drops_schema_view_prefix_and_variant(name: str) -> None:
    assert base_name(name) == "P_TIERS"


def test_base_name_keeps_v_prefix_of_a_table_outside_int() -> None:
    assert base_name("SDATRG.V_QQCH") == "V_QQCH"
