"""SQL partage hors des outils d'exploration (resolution d'identifiants)."""

from vivia.oracle.framework import DATA_SCHEMAS

# Tables et vues des schemas de donnees avec leur nom commun (`base`) : dans un *INT, la vue
# d'interface V_X et ses variantes V_X$C, $V, $CV portent le nom de la table X.
DATA_OBJECTS = rf"""
    SELECT owner, object_name, CASE WHEN owner LIKE '%INT'
        THEN REGEXP_REPLACE(object_name, '^V_|\$(C|V|CV)$') ELSE object_name END AS base
    FROM all_objects
    WHERE object_type IN ('TABLE', 'VIEW') AND REGEXP_LIKE(owner, '{DATA_SCHEMAS}')
"""

# L'objet demande (tout schema), et ceux de meme nom commun pour l'erreur s'il est introuvable
# (`:name` aussi : une table V_X hors *INT a pour nom commun V_X).
RESOLVE = f"""
    SELECT owner, object_name FROM ({DATA_OBJECTS}) WHERE base IN (:base, :name)
    UNION
    SELECT owner, object_name FROM all_objects
    WHERE object_name = :name AND object_type IN ('TABLE', 'VIEW')
"""
