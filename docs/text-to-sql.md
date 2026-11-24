# Text-to-SQL

## En bref

- **Quoi** : un agent qui aide à écrire et à exécuter du SQL sur le DWH à partir d'une question en français, en lecture seule.
- **Aujourd'hui** : outils déployés (chat Open WebUI, LLM local, 13 outils MCP). Utilisés surtout par des développeurs SQL, qui relisent le SQL produit.
- **Risque principal** : un SQL valide qui donne un chiffre faux sans le signaler. Tant que la justesse n'est pas mesurée, l'agent reste un assistant pour des personnes capables de relire le SQL.
- **Démarche** : mesurer d'abord, sur un périmètre limité, puis tester des pistes une par une (section 3).
- **Prochaine étape** : un jeu de questions réelles et un POC avec la team data.
- **Points ouverts** : périmètre du POC, critère d'élargissement, comparaison avec Oracle Select AI, droits (section 4).

Code : `src/vivia/tools/`. Feuille de route : [roadmap.md](roadmap.md).

## 1. Besoin

**Une partie des questions sur les données demande aujourd'hui l'aide de quelqu'un qui connaît les tables et le SQL.**

- **Délai** : sans SQL, il faut attendre un développeur ou un analyste. Une question simple peut prendre du temps.
- **Charge** : les data engineers répondent à des questions récurrentes.
- **Prise en main** : les utilisateurs SQL connaissent en général bien le DWH. Un nouvel arrivant, ou une table rarement utilisée, demande plus de temps pour trouver la bonne table et les bons filtres.

Gains possibles, à confirmer par la mesure :

- écrire plus vite une requête, avec un SQL visible et relisible ;
- moins de questions récurrentes pour les data engineers ;
- réutiliser les calculs fréquents au lieu de les réécrire.

### Le marché

- En 2026, les grandes plateformes data proposent un agent de ce type : Snowflake (Cortex Analyst), Databricks (Genie), Google (Looker Conversational Analytics), Microsoft (Fabric data agent), Omni. En open source : Nao.
- Gains publiés en ajoutant une couche sémantique, à modèle constant (part de réponses exactes) :

| Acteur | Sans | Avec | Source |
| --- | --- | --- | --- |
| Snowflake Cortex Analyst | 57 % | 78 % | éditeur |
| Databricks Genie | 64 % | 93-95 % | éditeur |
| Omni | 75 % | 95 % | éditeur |
| data.world | 17 % | 54 %, 73 % avec validation | papier publié |

- Ces chiffres viennent surtout des éditeurs, ne sont pas reproductibles et ne disent rien de notre DWH. Ils montrent une tendance, pas un résultat attendu. Sources dans [roadmap.md](roadmap.md).

## 2. Architecture actuelle

**L'agent explore le DWH avec des outils et écrit un SQL. Le code vérifie seulement que ce SQL est en lecture seule, pas que le calcul est juste.**

```mermaid
flowchart TD
  Q["Question en français"] --> E
  E["1. Exploration (LLM + outils MCP)<br/>tables, colonnes, SQL des opérations"] --> C
  C["2. Écriture du SQL (LLM)<br/>SQL libre"] --> V
  V["3. Contrôle (code, sans LLM)<br/>un seul SELECT, volume borné"] --> X
  V -- "refus + conseil" --> C
  X["4. Exécution (Oracle)<br/>lecture seule"] --> R
  X -- "erreur + conseil" --> C
  R["5. Réponse<br/>chiffre + SQL, à relire"]
```

### 1. Exploration (LLM et outils MCP)

- **Trouver les tables** : par nom (`search_objects`) et par vocabulaire métier (`lookup_glossary`).
- **Comprendre** : colonnes, volumétrie et profil (`describe_table`), valeurs d'une colonne (`list_distinct_values`), vérification d'une clé (`check_grain`).
- **Partir du SQL existant** : le SQL des opérations ETL qui alimentent la table (`get_operation`). `M_OPERATION` montre comment les calculs sont faits en production.

### 2. Écriture du SQL (LLM)

- Le LLM écrit le SQL librement, en s'appuyant sur ce qu'il a lu à l'étape 1.

### 3. Contrôle (code, sans LLM)

- Une seule instruction `SELECT` par appel ; toute écriture est refusée.
- Nombre de lignes et durée limités.
- Ce contrôle ne vérifie ni les jointures, ni les filtres, ni le résultat.

### 4. Exécution (Oracle)

- Erreur Oracle renvoyée à l'agent avec un conseil (« table inconnue : utiliser `search_objects` »).

### 5. Réponse

- Le chiffre et le SQL exécuté, que l'utilisateur doit relire.

### Composants

| Composant | Rôle |
| --- | --- |
| Open WebUI | interface de chat, comptes et droits par groupe |
| LLM local (Ollama) | comprend la question, choisit les outils, écrit le SQL |
| Serveur MCP vivia | outils en lecture seule : exploration, SQL des opérations, lineage |
| Oracle | le DWH, interrogé en lecture seule |
| Phoenix | trace chaque échange et les votes des utilisateurs ; harnais d'évaluation |

Les données ne sortent pas du réseau : le LLM tourne en local.

## 3. Pistes à mesurer

**Aucune piste n'est décidée. Chacune sera gardée seulement si elle améliore le score mesuré sans ajouter de risque.**

Du plus simple au plus lourd :

1. **Requêtes validées** : des paires question → SQL relues par la team data. L'agent part de la plus proche au lieu d'écrire de zéro.
2. **Contrôle du SQL avant exécution** : le code vérifie que les jointures sont déjà utilisées dans `M_OPERATION`, que les filtres de validité sont présents et qu'aucune jointure ne double les lignes. Vise les erreurs silencieuses.
3. **Hypothèses dites** : face à une question ambiguë, l'agent pose une question à choix, ou affiche l'hypothèse retenue (« j'ai compté les lignes valides au 31/12 »).
4. **Contrat sémantique** : chaque métrique fréquente est définie une fois (calcul, grain, filtres obligatoires, table de référence, responsable). L'agent choisit métriques et axes ; un compilateur sans LLM écrit le SQL. Le plus coûteux à construire et à maintenir.

Chaque piste est ajoutée seule et évaluée sur le même jeu de questions.

## 4. État

**Les outils fonctionnent en SQL libre, pour des utilisateurs qui relisent le SQL. Rien n'est encore mesuré.**

### Existe

- Open WebUI, LLM local (qwen3:8b), serveur MCP avec 13 outils, Phoenix.
- Les 5 étapes de l'architecture actuelle.
- Harnais d'évaluation avec 13 questions de démonstration.
- Une passerelle vers un LLM plus puissant est prévue dans la configuration.

### Reste à faire, dans l'ordre

1. **Mesurer** : un jeu de 60 à 80 questions réelles avec la bonne réponse, écrit par la team data.
2. **POC team data** : un domaine, quelques tables, des utilisateurs qui savent relire le SQL. Score de départ avec les outils actuels.
3. **Tester les pistes** de la section 3, une par une.
4. **Élargir** seulement si le score et la maîtrise des risques le justifient, et après avoir réglé les droits.

### Décisions

- **Périmètre du POC** : quel domaine, quelles tables.
- **Critère d'élargissement** : quel score minimal, sur quelles questions, avant d'ouvrir à d'autres utilisateurs.
- **Oracle Select AI** : à tester sur le même jeu de questions avant toute décision. Bloqué : l'image Docker n'est pas téléchargeable depuis le réseau interne. Hypothèse à vérifier : Select AI s'appuie sur le dictionnaire Oracle, vide à 99 %, et ne connaît ni `M_OPERATION`, ni le glossaire, ni les filtres de validité.
- **Modèle** : garder qwen3:8b ou passer à un modèle plus puissant, après mesure.
- **Droits** : l'agent lit le DWH avec un compte technique. À régler avant d'ouvrir au-delà de la team data.

## 5. Limites

**La justesse n'est pas encore mesurée, et une partie des erreurs possibles est silencieuse.**

- **Pas de mesure** : le jeu de test actuel compte 13 questions de démonstration, avec des critères simples. Aucun score sur des questions réelles.
- **Plafond réaliste** : sur un schéma d'entreprise, la littérature place le plafond entre 60 et 80 % de réponses exactes. En conversation sur plusieurs tours, le score baisse encore. Une partie des réponses sera donc fausse, même dans le meilleur cas.
- **Erreurs silencieuses** : une jointure qui double les lignes ou un filtre de validité oublié donnent un SQL valide et un chiffre faux. Rien ne les détecte aujourd'hui (piste 2).
- **Questions ambiguës** : les LLM choisissent souvent une interprétation sans le dire (piste 3).
- **Tables peu documentées** : l'agent déduit le sens des colonnes du SQL et des données. La rétro-doc réduit ce manque.
- **Modèle local** : confidentialité totale, mais capacité limitée (qwen3:8b).
- **Droits** : le compte technique peut voir plus que l'utilisateur qui pose la question.
