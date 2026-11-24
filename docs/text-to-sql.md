# Text-to-SQL : interroger le DWH en langage naturel

> Draft du 24/11/2026.

## En bref

- **Quoi** : un agent qui répond à une question métier en écrivant et en exécutant lui-même le SQL sur le DWH, en lecture seule.
- **Aujourd'hui** : les outils sont déployés et fonctionnent (chat Open WebUI, LLM local, 13 outils). Ils servent surtout aux développeurs SQL pour écrire et comprendre du code, pas encore au métier.
- **Cible** : répondre juste sur un **périmètre limité** (un domaine, un jeu de tables), plutôt que sur tout le DWH.
- **Leviers étudiés** : requêtes validées et contrat sémantique. Les éditeurs annoncent de gros gains ; **non mesuré chez nous**.
- **Prochaine étape** : un POC sur des cas de la team data, avec son manager comme premier utilisateur. Puis les utilisateurs SQL en libre-service.
- **Limite principale** : la justesse des réponses n'est pas encore mesurée.
- **Points ouverts** : benchmark d'Oracle Select AI, pas encore fait (section 3).

Détail ci-dessous, une section par sujet. Code : `src/vivia/tools/`. Feuille de route : `docs/roadmap.md`.

## 1. Besoin

**Aujourd'hui, une question métier sur les données passe par quelqu'un qui connaît les tables et sait écrire le SQL.**

Trois conséquences :

- **Délai** : le métier attend un développeur SQL ou un analyste pour chaque chiffre. Une question simple peut prendre des jours.
- **Charge** : la dizaine de data engineers répond à ces questions au lieu de faire évoluer le DWH.
- **Incohérence métier / technique** : le même mot (« encours », « tiers actif ») n'a pas toujours le même calcul selon qui écrit la requête. Deux équipes peuvent sortir deux chiffres différents.

Les utilisateurs SQL en libre-service ont déjà accès à certaines tables. Mais pour écrire une requête juste, il faut savoir quelle table fait foi, ce que représente une ligne et quels filtres de validité appliquer. Ces informations ne sont presque jamais écrites (voir la rétro-doc).

**Ce que ça change si ça marche** :

- le métier obtient un chiffre en minutes, avec le SQL qui l'a produit ;
- les data engineers sont libérés des questions récurrentes ;
- un calcul défini une fois est réutilisé par tous : métier et technique parlent du même chiffre.

**Le marché avance vite.** En 2026, les grandes plateformes data intègrent toutes un agent qui interroge les données en langage naturel : Snowflake (Cortex Analyst), Databricks (Genie), Google (Looker Conversational Analytics), Microsoft (Fabric data agent), Omni. Des solutions open source existent aussi, comme Nao. Cette fonction devient un standard de l'outillage data.

## 2. Fonctionnement

**L'agent explore le DWH avec des outils, puis écrit le SQL. Le code contrôle ce qui est exécuté.**

Pour répondre à une question, l'agent enchaîne :

1. **Trouver** les tables : recherche par nom (`search_objects`) et par vocabulaire métier (`lookup_glossary`).
2. **Comprendre** : colonnes, volumétrie et profil des données (`describe_table`), valeurs possibles d'une colonne (`list_distinct_values`), vérification d'une clé (`check_grain`).
3. **S'inspirer du SQL existant** : le SQL des opérations ETL qui alimentent la table (`get_operation`). Il montre comment le calcul est déjà fait en production.
4. **Exécuter** la requête (`run_select`) et répondre avec le chiffre et le SQL.

Garde-fous, appliqués par le code et pas par le LLM :

- **Lecture seule** : une seule instruction `SELECT` par appel, vérifiée avant envoi à Oracle. Toute écriture est refusée.
- **Volume borné** : nombre de lignes et durée limités.
- **Erreurs exploitables** : une erreur Oracle revient à l'agent avec un conseil (« table inconnue : utiliser `search_objects` »). L'agent se corrige seul.
- **Données internes** : le LLM tourne en local. Aucune donnée ne sort du réseau.

**Un avantage propre au DWH.** La table `M_OPERATION` contient le SQL de chaque opération ETL : c'est tout le savoir de calcul de l'entreprise, déjà écrit, versionné et relié au lineage. Les éditeurs doivent reconstruire ce corpus à partir de journaux de requêtes bruités. Il est aujourd'hui lu par l'agent, mais pas encore exploité pour générer des requêtes (section 3).

## 3. Architecture

**Aujourd'hui l'agent écrit du SQL libre. La cible : il choisit dans un cadre défini, et le code vérifie avant d'exécuter.**

```mermaid
flowchart LR
  subgraph Aujourd'hui
    A1["Question<br/>en français, sur tout le DWH"] --> A2["Agent LLM<br/>explore avec les outils"] --> A3["SQL libre<br/>écrit par le LLM, non vérifié"] --> A4["Oracle<br/>lecture seule, volume borné"]
  end
  subgraph Cible
    B1["Question<br/>sur un périmètre limité"] --> B2["Agent LLM<br/>choisit métriques ou requête validée"] --> B3["SQL vérifié<br/>par le code, sans LLM"] --> B4["Réponse<br/>chiffre, SQL et hypothèses dites"]
  end
```

La différence est à la 3e étape : dans la cible, aucun SQL n'atteint Oracle sans contrôle déterministe.

### Ce qui existe

| Composant | Rôle |
| --- | --- |
| Open WebUI | interface de chat, comptes et droits par groupe |
| LLM local (Ollama, qwen3:8b) | comprend la question, choisit les outils, écrit le SQL |
| Serveur MCP vivia | 13 outils en lecture seule : exploration, SQL des opérations, lineage |
| Oracle | le DWH, interrogé en lecture seule |
| Phoenix | trace chaque échange et les votes des utilisateurs |

Une passerelle vers un LLM plus puissant est déjà prévue dans la configuration, si le modèle local sature.

### La cible

L'objectif est une **performance mesurée sur un périmètre limité**, pas un agent qui répond à tout. Quatre leviers, du plus simple au plus lourd :

1. **Requêtes validées** : des paires question → SQL relues par la team data. L'agent part de la plus proche au lieu d'écrire de zéro.
2. **Validation avant exécution** : le code vérifie le SQL généré. Jointures déjà utilisées dans `M_OPERATION`, filtres de validité présents, pas de doublement des lignes par une jointure.
3. **Hypothèses dites** : quand la question est ambiguë, l'agent pose une question à choix ou dit quel choix il a fait (« j'ai compté les lignes valides au 31/12 »).
4. **Contrat sémantique** : chaque métrique est définie une fois (calcul, grain, filtres obligatoires, table qui fait foi, responsable). L'agent choisit métriques et axes ; un compilateur sans LLM écrit le SQL.

**Aucun de ces leviers n'a encore été mesuré chez nous.** Leur effet réel est l'objet du POC.

### Ce qu'annonce le marché

Gains publiés, à modèle constant, en ajoutant une couche sémantique (part de réponses exactes) :

| Acteur | Sans | Avec | Source |
| --- | --- | --- | --- |
| Snowflake Cortex Analyst | 57 % | 78 % | éditeur |
| Databricks Genie | 64 % | 93-95 % | éditeur |
| Omni | 75 % | 95 % | éditeur |
| data.world | 17 % | 54 %, 73 % avec validation | papier publié |

Les chiffres d'éditeurs ne sont pas reproductibles. Ils donnent une tendance, pas une promesse : tous trouvent un gain de 20 à 35 points. Nao (open source) suit la même approche, sans chiffre publié de ce type. Sources dans `docs/roadmap.md`.

### Oracle Select AI : à comparer

Oracle propose Select AI, du text-to-SQL intégré à la base. **Il doit être testé sur le même jeu de questions avant toute décision. Ce n'est pas encore fait** : l'image Docker nécessaire n'est pas téléchargeable depuis le réseau interne.

Hypothèse à vérifier : Select AI s'appuie sur le dictionnaire Oracle, vide à 99 % dans notre DWH. Il ne connaît ni le SQL de `M_OPERATION`, ni le glossaire, ni les filtres de validité.

### Plan

1. **Mesurer** : un jeu de 60 à 80 questions réelles, avec la bonne réponse, écrit par la team data. Le harnais existe (Phoenix) ; les questions sont à écrire.
2. **POC team data** : un domaine, quelques tables, le manager de la team data comme premier utilisateur. Score de départ avec les outils actuels.
3. **Ajouter les leviers un par un** et mesurer chaque gain sur le même jeu. Select AI sur le même jeu.
4. **Ouvrir** aux utilisateurs SQL en libre-service si le score le justifie.

## 4. Limites

**La justesse n'est pas encore mesurée, et une partie des erreurs possibles est silencieuse.**

- **Pas de mesure** : le jeu de test actuel compte 13 questions de démonstration, avec des critères simples. Aucun score sur des questions réelles.
- **Plafond réaliste** : sur un schéma d'entreprise, la littérature place le plafond entre **60 et 80 %** de réponses exactes, pas 95 %. En conversation sur plusieurs tours, le score baisse encore. Cette attente est à annoncer dès le départ.
- **Erreurs silencieuses** : une jointure qui double les lignes ou un filtre de validité oublié donnent un SQL valide et un chiffre faux. Rien ne les détecte aujourd'hui (levier 2 de la cible).
- **Questions ambiguës** : face à une question ambiguë, les LLM choisissent souvent une interprétation sans le dire (levier 3).
- **Tables peu documentées** : l'agent déduit le sens des colonnes du SQL et des données. La rétro-doc réduit ce manque.
- **Modèle local** : confidentialité totale, mais capacité limitée (qwen3:8b). À mesurer avant de changer de modèle.
- **Droits** : l'agent lit le DWH avec un compte technique. Il peut donc voir plus que l'utilisateur qui pose la question. À régler avant d'ouvrir au-delà de la team data.
