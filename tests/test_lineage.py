import pytest
from sqlglot.errors import ParseError

from vivia.lineage import lineage, to_mermaid

SQL = """
INSERT INTO #SCH#.FACT_SALES (id, amount)
WITH c AS (SELECT * FROM #SCH#_STG.ORDERS o JOIN ref.customers cu ON o.cid = cu.id)
SELECT c.id, NVL(c.amount, 0) FROM c WHERE c.dt = TO_DATE('#DATE#', 'YYYYMMDD');

MERGE INTO dwh.dim_client d USING (SELECT * FROM stg_#ENV#.client) s ON (d.id = s.id)
WHEN MATCHED THEN UPDATE SET d.nom = s.nom
WHEN NOT MATCHED THEN INSERT (id, nom) VALUES (s.id, s.nom);

CREATE TABLE tmp_x AS SELECT a.* FROM dwh.dim_client a, #SCH#.FACT_SALES b WHERE a.id = b.id(+);

UPDATE dwh.dim_client d SET flag = 1 WHERE EXISTS (SELECT 1 FROM tmp_x t WHERE t.id = d.id);

SELECT * FROM dual;
"""


def test_lineage_tables() -> None:
    assert {(e["source"], e["target"]) for e in lineage(SQL)} == {
        ("#SCH#_STG.ORDERS", "#SCH#.FACT_SALES"),
        ("REF.CUSTOMERS", "#SCH#.FACT_SALES"),
        ("STG_#ENV#.CLIENT", "DWH.DIM_CLIENT"),
        ("DWH.DIM_CLIENT", "TMP_X"),
        ("#SCH#.FACT_SALES", "TMP_X"),
        ("TMP_X", "DWH.DIM_CLIENT"),
    }


COLUMNS_SQL = """
INSERT INTO #SCH#.FACT_SALES (id, amount)
WITH c AS (SELECT o.id, o.amount + cu.bonus AS total FROM #SCH#_STG.ORDERS o JOIN ref.cust cu
           ON o.cid = cu.id)
SELECT c.id, NVL(c.total, 0) FROM c UNION ALL SELECT h.id, h.amount FROM hist.sales h;

MERGE INTO dwh.client d USING (SELECT id, nom FROM stg_#ENV#.client) s ON (d.id = s.id)
WHEN MATCHED THEN UPDATE SET d.nom = s.nom
WHEN NOT MATCHED THEN INSERT (id, nom) VALUES (s.id, s.nom);

UPDATE dwh.client d SET flag = 1, ca = (SELECT SUM(f.amount) FROM #SCH#.FACT_SALES f
                                         WHERE f.id = d.id);

CREATE TABLE tmp_x AS SELECT a.id, b.amount mt FROM dwh.client a, #SCH#.FACT_SALES b;
"""


def test_lineage_columns() -> None:
    edges = lineage(COLUMNS_SQL, columns=True)
    assert {(e["source"], e["target"]) for e in edges if e["kind"] == "valeur"} == {
        ("#SCH#_STG.ORDERS.ID", "#SCH#.FACT_SALES.ID"),
        ("HIST.SALES.ID", "#SCH#.FACT_SALES.ID"),
        ("#SCH#_STG.ORDERS.AMOUNT", "#SCH#.FACT_SALES.AMOUNT"),
        ("REF.CUST.BONUS", "#SCH#.FACT_SALES.AMOUNT"),
        ("HIST.SALES.AMOUNT", "#SCH#.FACT_SALES.AMOUNT"),
        ("STG_#ENV#.CLIENT.ID", "DWH.CLIENT.ID"),
        ("STG_#ENV#.CLIENT.NOM", "DWH.CLIENT.NOM"),
        ("#SCH#.FACT_SALES.AMOUNT", "DWH.CLIENT.CA"),
        ("DWH.CLIENT.ID", "TMP_X.ID"),
        ("#SCH#.FACT_SALES.AMOUNT", "TMP_X.MT"),
    }
    # Jointures et MERGE ON : ces colonnes choisissent les lignes.
    assert {(e["source"], e["target"]) for e in edges if e["kind"] == "jointure"} == {
        ("#SCH#_STG.ORDERS.CID", "#SCH#.FACT_SALES.*"),
        ("REF.CUST.ID", "#SCH#.FACT_SALES.*"),
        ("STG_#ENV#.CLIENT.ID", "DWH.CLIENT.*"),
        ("#SCH#.FACT_SALES.ID", "DWH.CLIENT.CA"),  # correlee : la valeur de `ca`, pas les lignes
    }
    assert not [e for e in edges if e["kind"] == "filtre"]


def test_an_equality_between_two_tables_in_a_where_is_a_join() -> None:
    sql = "INSERT INTO t (c) SELECT a.x FROM a, b WHERE a.k = b.k(+) AND a.x > 0 AND a.y = a.z"
    kinds = {(e["source"], e["kind"]) for e in lineage(sql, columns=True) if e["kind"] != "valeur"}
    assert kinds == {
        ("A.K", "jointure"),
        ("B.K", "jointure"),
        ("A.X", "filtre"),
        ("A.Y", "filtre"),  # meme table des deux cotes : pas une jointure
        ("A.Z", "filtre"),
    }


def test_bare_names_are_read_in_the_schema_where_the_sql_runs() -> None:
    schema = {
        "DMDSTG": {"T_CLIENT": {"CD": "N"}},
        "SDESTG": {"T_CLIENT": {"CD": "N"}},
        "SDEINT": {"V_X": {"CD": "N"}},
        "SDETRG": {"P": {"CD": "N", "K": "N"}},
    }
    sql = "INSERT INTO P (CD, K) SELECT c.CD, x.CD FROM T_CLIENT c, V_X x"
    edges = lineage(sql, columns=True, schema=schema, target="SDETRG.P", home="SDEINT")
    assert edges == [
        # T_CLIENT n'est pas dans SDEINT : supposee, la zone SDE d'abord, avec ses candidats.
        {"source": "SDESTG.T_CLIENT.CD", "target": "SDETRG.P.CD", "kind": "valeur",
         "suppose": {"SDESTG.T_CLIENT": ["SDESTG.T_CLIENT", "DMDSTG.T_CLIENT"]}},
        # V_X est dans SDEINT : sure ; P est la cible declaree : sure.
        {"source": "SDEINT.V_X.CD", "target": "SDETRG.P.K", "kind": "valeur"},
    ]  # fmt: skip
    # Sans `home` (SQL hors operation) : tout nom sans schema est suppose, l'ordre alphabetique
    # decide, et les candidats le disent.
    blind = lineage(sql, columns=True, schema=schema, target="SDETRG.P")
    assert [e["suppose"] for e in blind] == [
        {"DMDSTG.T_CLIENT": ["DMDSTG.T_CLIENT", "SDESTG.T_CLIENT"]},
        {"SDEINT.V_X": ["SDEINT.V_X"]},
    ]


def test_star_with_and_without_schema() -> None:
    sql = "INSERT INTO t SELECT * FROM #S#.src"
    schema = {"TPL#S#": {"SRC": {"A": "INT", "B": "INT"}}}
    assert lineage(sql, columns=True) == [{"source": "#S#.SRC.*", "target": "T.*", "kind": "table"}]
    assert lineage(sql, columns=True, schema=schema) == [
        {"source": "#S#.SRC.A", "target": "T.A", "kind": "valeur"},
        {"source": "#S#.SRC.B", "target": "T.B", "kind": "valeur"},
    ]


def test_filter_columns_point_at_the_whole_target_table() -> None:
    schema = {"S": {"T": {"X": "N"}, "SRC": {"A": "N", "F": "N"}, "REF": {"K": "N"}}}
    sql = (
        "INSERT INTO S.T (X) WITH c AS (SELECT A, F FROM S.SRC) SELECT c.A FROM c "
        "WHERE c.F > 0 AND EXISTS (SELECT 1 FROM S.REF r WHERE r.K = c.A)"
    )
    edges = {(e["source"], e["target"], e["kind"]) for e in lineage(sql, True, schema)}
    assert edges == {
        ("S.SRC.A", "S.T.X", "valeur"),
        ("S.SRC.F", "S.T.*", "filtre"),  # a travers la CTE
        ("S.SRC.A", "S.T.*", "jointure"),  # colonne correlee de l'EXISTS
        ("S.REF.K", "S.T.*", "jointure"),
    }
    update = "UPDATE S.T t SET X = 1 WHERE t.X IN (SELECT K FROM S.REF)"
    assert lineage(update, True, schema) == [
        {"source": "1", "target": "S.T.X", "kind": "constante"},
        {"source": "S.REF.K", "target": "S.T.*", "kind": "filtre"},  # pas T -> T
    ]


def test_a_filter_column_that_cannot_be_followed_is_reported() -> None:
    schema = {"S": {"T": {"X": "N"}, "A": {"ID": "N"}, "B": {"ID": "N"}}}
    sql = (
        "INSERT INTO S.T (X) SELECT a.ID FROM S.A a, S.B b "
        "WHERE a.ID = b.ID AND CODE = 'X' AND ROWNUM < 10"
    )
    edges = {(e["source"], e["target"], e["kind"]) for e in lineage(sql, True, schema)}
    assert ("CODE", "S.T.*", "non_resolue") in edges  # deux tables : a qui est CODE ?
    assert not {e for e in edges if e[0] == "ROWNUM"}  # pseudo-colonne, pas un oubli


def test_an_unexpanded_star_is_a_table_level_edge_unless_the_column_is_named() -> None:
    schema = {"S": {"T": {"X": "N", "Y": "N"}, "SRC": {"A": "N"}}}
    star = "INSERT INTO S.T SELECT u.*, s.A FROM S.SRC s, X.INCONNUE u"
    assert lineage(star, True, schema) == [
        {"source": "X.INCONNUE.*", "target": "S.T.*", "kind": "table"}
    ]
    named = "INSERT INTO S.T (X) WITH c AS (SELECT * FROM X.INCONNUE) SELECT c.k FROM c"
    assert lineage(named, True, schema) == [
        {"source": "X.INCONNUE.K", "target": "S.T.X", "kind": "valeur"}
    ]


def test_mermaid() -> None:
    md = to_mermaid(lineage(COLUMNS_SQL, columns=True), columns=True)
    assert md.startswith("```mermaid\nflowchart LR\n")
    assert 'subgraph t0["#35;SCH#35;_STG.ORDERS"]' in md
    assert "-->" in md


def test_template_as_value() -> None:
    sql = (
        "INSERT INTO t (d, j, x, c_#X#) SELECT sysdate, #pndate#, a, b_#X# FROM src"
        " WHERE dt = #pndate#"
    )
    assert lineage(sql, columns=True) == [
        {"source": "SYSDATE", "target": "T.D", "kind": "constante"},
        {"source": "'#PNDATE#'", "target": "T.J", "kind": "constante"},
        {"source": "SRC.A", "target": "T.X", "kind": "valeur"},
        {"source": "SRC.B_#X#", "target": "T.C_#X#", "kind": "valeur"},
        {"source": "SRC.DT", "target": "T.*", "kind": "filtre"},  # seule table : sans prefixe
    ]


def test_select_only_script_with_target() -> None:
    sql = "WITH a AS (SELECT id, mt FROM #SCH#.src) SELECT sysdate d, #pndate# j, a.id, a.mt FROM a"
    assert lineage(sql) == []
    assert lineage(sql, target="#SCH#.dst") == [
        {"source": "#SCH#.SRC", "target": "#SCH#.DST", "kind": "valeur"}
    ]
    assert lineage(sql, columns=True, target="#SCH#.dst") == [
        {"source": "SYSDATE", "target": "#SCH#.DST.D", "kind": "constante"},
        {"source": "'#PNDATE#'", "target": "#SCH#.DST.J", "kind": "constante"},
        {"source": "#SCH#.SRC.ID", "target": "#SCH#.DST.ID", "kind": "valeur"},
        {"source": "#SCH#.SRC.MT", "target": "#SCH#.DST.MT", "kind": "valeur"},
    ]


def test_insert_without_column_list_uses_the_dictionary_order() -> None:
    schema = {"S": {"V": {"ID": "N", "NOM": "V"}}, "T": {"X": {"A": "N", "B": "V"}}}
    edges = lineage("INSERT INTO T.X SELECT v.ID, v.NOM FROM S.V v", columns=True, schema=schema)
    assert edges == [
        {"source": "S.V.ID", "target": "T.X.A", "kind": "valeur"},
        {"source": "S.V.NOM", "target": "T.X.B", "kind": "valeur"},
    ]


def test_join_marks_are_stripped_outside_strings_and_comments() -> None:
    from vivia.oracle.framework import strip_noise

    sql = "WHERE a.ID = b.ID(+) AND c.X ( + ) = 1 AND d = '(+)' -- (+) reste\n AND e = f.G(+)"
    assert strip_noise(sql) == (
        "WHERE a.ID = b.ID AND c.X  = 1 AND d = '(+)' -- (+) reste\n AND e = f.G"
    )


def test_glob_alias_and_interval_precision_are_parsed() -> None:
    schema = {"S": {"A": {"X": "V", "D": "V"}}}
    sql = (
        "INSERT INTO T (P, Q, R) SELECT glob.X, 'k' || GLOB.X,"
        " CAST(glob.D AS INTERVAL DAY(9) TO SECOND(9)) FROM S.A glob"
    )
    edges = lineage(sql, columns=True, schema=schema)
    assert {(e["source"], e["target"]) for e in edges} == {
        ("S.A.X", "T.P"),
        ("S.A.X", "T.Q"),
        ("S.A.D", "T.R"),
    }


@pytest.mark.parametrize(
    "table",
    ["S.C0$A", '"S"."C0$A"', "s.cx$a", "#S#.C0$A", "#S.C0$A#", "S.#C0$A#", "#S#.#CX$A#"],
)
def test_framework_prefixes_are_dropped(table: str) -> None:
    schema = {"S": {"A": {"X": "V"}, "T": {"P": "V"}}}
    sql = f"INSERT INTO S.C0$T (P) SELECT a.X || 'C0$' FROM {table} a"
    edges = lineage(sql, columns=True, schema=schema)
    assert [(e["source"], e["target"]) for e in edges] == [("S.A.X", "S.T.P")]


def test_a_table_in_several_schemas_takes_the_trg_one_or_the_first_found() -> None:
    columns = {"A": "N"}
    schema = {"DMDSTG": {"T": columns}, "SDESTG": {"T": columns, "U": columns}}
    sql = "INSERT INTO X (P, Q) SELECT t.A, u.A FROM T t JOIN U u ON t.A = u.A"
    edges = lineage(sql, columns=True, schema=schema)
    assert {e["source"] for e in edges} == {"DMDSTG.T.A", "SDESTG.U.A"}
    schema["SDETRG"] = {"T": columns}
    assert {e["source"] for e in lineage(sql, columns=True, schema=schema)} == {
        "SDETRG.T.A",
        "SDESTG.U.A",
    }


def test_a_source_missing_from_trg_is_read_from_its_int_view() -> None:
    columns = {"A": "N"}
    schema = {"SDEINT": {"V_T$V": columns, "V_T$CV": columns}, "SDESTG": {"T": columns}}
    sql = "INSERT INTO X (P, Q) SELECT T.A, t2.A FROM T, T t2"
    edges = lineage(sql, columns=True, schema=schema)
    assert {e["source"] for e in edges} == {"SDEINT.V_T$V.A"}  # $V avant $CV, avant SDESTG
    schema["SDEINT"]["V_T$C"] = columns
    assert {e["source"] for e in lineage(sql, columns=True, schema=schema)} == {"SDEINT.V_T$C.A"}
    schema["SDETRG"] = {"T": columns}
    assert {e["source"] for e in lineage(sql, columns=True, schema=schema)} == {"SDETRG.T.A"}


def test_a_missing_qualified_table_is_read_from_the_int_view_of_its_zone() -> None:
    columns = {"A": "N"}
    schema = {"DMDINT": {"V_T": columns}, "SDEINT": {"V_T$C": columns, "V_U$CV": columns}}
    sql = "INSERT INTO X (P, Q) SELECT t.A, u.A FROM SDETRG.T t, #SCH#.U u"
    edges = lineage(sql, columns=True, schema=schema)
    assert {e["source"] for e in edges} == {"SDEINT.V_T$C.A", "SDEINT.V_U$CV.A"}
    schema["SDEINT"]["V_T"] = columns  # V_ sans suffixe d'abord ; DMDINT n'est pas la zone SDE
    assert "SDEINT.V_T.A" in {e["source"] for e in lineage(sql, columns=True, schema=schema)}


def test_a_column_sqlglot_cannot_follow_does_not_lose_the_others() -> None:
    schema = {"S": {"A": {"ID": "N", "X": "N"}, "B": {"ID": "N", "X": "N"}}}
    sql = (
        "INSERT INTO T (P, Q) SELECT ID, X FROM "
        '(SELECT "ID" AS "id", X FROM S.A UNION SELECT ID, X FROM S.B)'
    )
    edges = lineage(sql, columns=True, schema=schema)
    assert {(e["source"], e["target"], e["kind"]) for e in edges} == {
        ("ID", "T.P", "non_resolue"),  # signalee avec son expression, pas perdue en silence
        ("S.A.X", "T.Q", "valeur"),
        ("S.B.X", "T.Q", "valeur"),
    }


def test_a_bare_select_is_matched_to_its_target_by_alias_not_by_position() -> None:
    cols = {"MT_F": "N", "MT_BLCG": "N", "MT_PJ": "N"}
    schema = {"S": {"T": cols, "SRC": {"A": "N", "B": "N", "C": "N"}}}
    sql = "SELECT s.A AS MT_BLCG, s.B AS MT_PJ, s.C AS MT_F FROM S.SRC s"
    edges = lineage(sql, columns=True, schema=schema, target="S.T")
    assert {(e["source"], e["target"]) for e in edges} == {
        ("S.SRC.A", "S.T.MT_BLCG"),
        ("S.SRC.B", "S.T.MT_PJ"),
        ("S.SRC.C", "S.T.MT_F"),
    }
    # Un alias absent de la cible, ou une expression sans alias, ne decale pas les autres.
    sql2 = "SELECT s.A + 1, s.B AS MT_PJ, s.A AS AUTRE, s.C AS MT_F FROM S.SRC s"
    edges = lineage(sql2, columns=True, schema=schema, target="S.T")
    assert {(e["source"], e["target"]) for e in edges} == {
        ("S.SRC.B", "S.T.MT_PJ"),
        ("S.SRC.C", "S.T.MT_F"),
    }
    # INSERT sans liste : Oracle range par position, quels que soient les alias.
    edges = lineage("INSERT INTO S.T " + sql, columns=True, schema=schema)
    assert ("S.SRC.A", "S.T.MT_F") in {(e["source"], e["target"]) for e in edges}


def test_columns_after_an_unexpanded_star_are_not_matched_by_position() -> None:
    schema = {"S": {"T": {"X": "N", "Y": "N"}, "SRC": {"A": "N"}}}
    sql = "INSERT INTO S.T SELECT u.*, s.A FROM S.SRC s, X.INCONNUE u"
    targets = {e["target"] for e in lineage(sql, columns=True, schema=schema)}
    assert "S.T.Y" not in targets  # s.A n'alimente pas forcement Y : le `*` peut tout couvrir


def test_join_mark_inside_a_select_expression_does_not_warn(
    caplog: pytest.LogCaptureFixture,
) -> None:
    schema = {"S": {"A": {"ID": "N", "X": "V"}, "B": {"ID": "N", "Y": "V"}}}
    sql = "INSERT INTO T (P,Q) SELECT a.X, NVL(b.Y(+), 'n') FROM S.A a, S.B b WHERE a.ID = b.ID(+)"
    with caplog.at_level("WARNING", logger="sqlglot"):
        edges = lineage(sql, columns=True, schema=schema)
    assert {(e["source"], e["target"], e["kind"]) for e in edges} == {
        ("S.A.X", "T.P", "valeur"),
        ("S.B.Y", "T.Q", "valeur"),
        ("S.A.ID", "T.*", "jointure"),  # cle de la jointure externe
        ("S.B.ID", "T.*", "jointure"),
    }
    assert "(+)" not in caplog.text


def test_templated_table_name_is_the_table() -> None:
    schema = {"S": {"V_A": {"ID": "N", "X": "V", "D": "D"}}}
    sql = (
        "INSERT INTO #S.T# (P) SELECT a.X FROM #S.V_A# a "
        "WHERE a.D <= TO_DATE('#PNDATE#','YYYYMMDD')"
    )
    edges = lineage(sql, columns=True, schema=schema)
    assert edges == [
        {"source": "S.V_A.X", "target": "S.T.P", "kind": "valeur"},
        {"source": "S.V_A.D", "target": "S.T.*", "kind": "filtre"},
    ]
    assert lineage(sql) == [{"source": "S.V_A", "target": "S.T", "kind": "valeur"}]


# Formes de `#` et de `&` rencontrees dans M_OPERATION : ce que le masquage accepte, et ce
# qu'il refuse. Fige le comportement avant le run de couverture (voir docs/roadmap.md, P0).
TEMPLATE_FORMS = {
    "#S.T#": "S.T",  # le cas courant : le template porte le nom exact de la table
    "#S#.T": "#S#.T",  # schema seul templatifie : le nom reste visible dans le graphe
    "#S#.#T#": "#S#.#T#",
    "#S_STG#.T": "#S_STG#.T",
    "#S.T$1#": "S.T$1",  # `$` est un caractere d'identifiant Oracle valide
    "#S$X.T#": "S$X.T",
    "#S.T#@LNK": "S.T@LNK",
    '"#S.T#"': "S.T",
    "#A.B.C#": "A.B.C",
    # Blancs et retours a la ligne dans le gabarit, comme en prod : retires.
    "#S. T#": "S.T",
    "#S.T\n#": "S.T",
    "#\nS#.T": "#S#.T",
    "#S#\n.#T\n#": "#S#.#T#",
}
TEMPLATE_FORMS_REJECTED = (
    "#S.T-1#",  # `-` n'est pas un caractere d'identifiant
    "&&sch..T",  # variable de substitution SQL*Plus, pas un template du framework
    "&sch..T",
)


def test_every_template_form_resolves_to_a_table_name() -> None:
    for form, expected in TEMPLATE_FORMS.items():
        edges = lineage(f"SELECT a.id FROM {form} a", target="X.Y")
        assert edges == [{"source": expected, "target": "X.Y", "kind": "valeur"}], form


def test_unsupported_forms_fail_loudly_and_are_reported() -> None:
    from vivia.lineage.build import odd_templates

    for form in TEMPLATE_FORMS_REJECTED:
        sql = f"SELECT a.id FROM {form} a"
        with pytest.raises(ParseError):
            lineage(sql, target="X.Y")
        assert odd_templates(sql), form  # jamais un echec muet : la forme est signalee


def test_templated_names_found_in_the_dictionary_resolve_their_columns() -> None:
    # #DMDTRG#.#T_SIMLEY# : sans le dictionnaire, la table est inconnue et la colonne non prefixee
    # `cd_calendrier` ne peut etre rattachee a aucune source.
    schema = {"DMDTRG": {"T_SIMLEY": {"CD_CALENDRIER": "V"}, "T_OUT": {"A": "V"}}}
    sql = "INSERT INTO #DMDTRG#.#T_OUT# (A) SELECT cd_calendrier FROM #DMDTRG#.#T_SIMLEY#"
    edges = lineage(sql, columns=True, schema=schema)
    assert edges == [
        {"source": "DMDTRG.T_SIMLEY.CD_CALENDRIER", "target": "DMDTRG.T_OUT.A", "kind": "valeur"}
    ]


def test_table_behind_an_unknown_template_schema_is_found_by_name() -> None:
    schema = {"DMDTRG": {"T_SIMLEY": {"CD_CALENDRIER": "V"}}}
    sql = "INSERT INTO #SCH#.T_OUT (A) SELECT s.CD_CALENDRIER FROM #SCH#.T_SIMLEY s"
    edges = lineage(sql, columns=True, schema=schema)
    # La table lue est retrouvee par son nom ; la cible, absente du dictionnaire, reste masquee.
    assert edges == [
        {
            "source": "DMDTRG.T_SIMLEY.CD_CALENDRIER",
            "target": "#SCH#.T_OUT.A",
            "kind": "valeur",
            "suppose": {"DMDTRG.T_SIMLEY": ["DMDTRG.T_SIMLEY"]},  # seul candidat, mais suppose
        }
    ]


def test_a_column_placed_by_position_is_flagged() -> None:
    schema = {
        "S": {"A": {"ID": "N", "LIB": "N", "MT": "N"}, "T": {"ID": "N", "NOM": "N", "M": "N"}}
    }
    edges = lineage("SELECT a.ID, a.LIB AS NOM, a.MT FROM S.A a", True, schema, target="S.T")
    assert [(e["target"], e.get("par_position", False)) for e in edges] == [
        ("S.T.ID", False),
        ("S.T.NOM", False),
        ("S.T.M", True),  # MT ne nomme aucune colonne de T : rangee a sa position
    ]
