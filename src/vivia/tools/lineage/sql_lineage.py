from vivia import lineage as lineage_parser
from vivia.tools import tool


@tool
def sql_lineage(sql: str, columns: bool = False, target: str = "") -> str:
    """Lineage d'un script SQL Oracle (INSERT, MERGE, UPDATE, CREATE AS, ou SELECT + `target`) :
    graphe Mermaid source -> cible, puis la liste des aretes.
    """
    edges = lineage_parser.lineage(sql, columns=columns, target=target or None)
    if not edges:
        return "Aucune arete : ni INSERT, MERGE, UPDATE ou CREATE AS, ni SELECT avec `target`."
    lines = [f"- `{e['source']}` -> `{e['target']}`" for e in edges]
    return lineage_parser.to_mermaid(edges, columns) + "\n".join(lines)
