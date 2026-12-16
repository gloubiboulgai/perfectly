# À relire : méthode d'analyse d'impact pour l'agent

Brouillon du 2026-12-16. La méthode est le skill Open WebUI `analyse-impact`
(`src/openwebui/skills/analyse-impact/SKILL.md`). Le prompt système dit de le charger avant toute
analyse d'impact.

## Points ouverts

- **Sous-agents** : une analyse sur plusieurs chaînes en délègue une par sous-agent. Le skill
  dit de leur passer la méthode dans `context` ; à vérifier qu'ils la suivent.
- **Autres skills** : un skill par type de demande (rétro-doc, incident...), chacun cité dans
  `src/openwebui/prompts/agent.md`, section « Charger le skill de la demande ».
- **Ce que la méthode demande au code** :
  - `find_impacts` sur plusieurs colonnes en un appel, colonnes finales dédoublonnées ;
  - le zoom en boucle sur chaque chaîne coûte des appels : une sortie plus compacte par chaîne
    (colonnes finales seulement) suffirait à l'étape 1 ;
  - savoir si une étape est une copie, une agrégation ou un `CASE` éviterait des
    `get_operation` : le parseur pourrait l'écrire dans `edges.csv` (colonne `calcul`).
- **Évals** : un cas par ligne du tableau de l'étape 3 du skill, avec une référence qui dit ce qui est
  touché et ce qui est écarté. À ajouter dans `benchmark_questions/*/impact`.
