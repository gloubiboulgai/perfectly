"""Mise en forme partagee par plusieurs outils. Le formatage propre a un outil vit dans son
fichier (section `format`)."""

import oracledb

MAX_CHARS = 8000  # ~2000 tokens


def markdown_table(
    columns: list[str], rows: list[tuple], limit: int, total: int | None = None
) -> str:
    """Tableau Markdown borne a `limit` lignes, avec une note explicite si tronque. Un `|` ou
    un retour a la ligne dans une valeur (SQL `||`, commentaire) couperait la ligne : echappes."""
    shown = rows[:limit]
    head = "| " + " | ".join(columns) + " |"
    sep = "| " + " | ".join("---" for _ in columns) + " |"
    lines = [head, sep]
    lines += ["| " + " | ".join(_cell(v) for v in row) + " |" for row in shown]
    text = "\n".join(lines)
    remaining = (total if total is not None else len(rows)) - len(shown)
    if remaining > 0:
        text += f"\n\n… {remaining} ligne(s) de plus, preciser le filtre."
    return text


def _cell(value: object) -> str:
    return "" if value is None else " ".join(str(value).split()).replace("|", "\\|")


def truncate(text: str, limit: int = MAX_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n\n… tronque a {limit} caracteres, preciser la demande."


_TIMEOUT = "Delai depasse : restreindre la requete (filtre, moins de colonnes ou de lignes)."
_HINTS = {  # conseil par erreur Oracle : ce que l'agent peut essayer ensuite
    "ORA-00942": "Table ou vue inexistante ou non accessible : verifier le nom (search_objects).",
    "ORA-00904": "Colonne ou nom invalide : lister les colonnes avec describe_table.",
    "ORA-01031": "Droits insuffisants sur cet objet.",
    "ORA-01013": _TIMEOUT,
    "DPY-4024": _TIMEOUT,
    "DPY-6005": "Connexion a la base impossible : prevenir l'administrateur.",
}


def oracle_error(err: oracledb.Error) -> str:
    """Erreur Oracle : code, message, et un conseil quand on en connait un."""
    error = err.args[0] if err.args else None
    code = getattr(error, "full_code", None) or type(err).__name__
    message = " ".join(str(getattr(error, "message", err)).split())
    return " ".join(filter(None, [f"Erreur Oracle {code} : {message}", _HINTS.get(code)]))


def operation_title(
    chaine: str, flux: str, nr: int, description: str | None, cible: str | None
) -> str:
    """En-tete d'une operation ELT, le meme dans tous les outils d'operations."""
    return f"{chaine}.{flux} op {nr} -> `{cible}`" + (f" — {description}" if description else "")
