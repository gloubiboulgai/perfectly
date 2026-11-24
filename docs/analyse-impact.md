# Analyse d'impact : suivre une colonne de la source au datamart

> Draft du 24/11/2026. Concepts détaillés du lineage : [lineage.md](lineage.md).

## En bref

- **Quoi** : un graphe qui relie chaque colonne du DWH à ses colonnes sources, calculé à partir du SQL réellement exécuté (opérations ETL et vues).
- **Deux questions** : qu'est-ce qui dépend de cette colonne (`find_impacts`) ? D'où vient cette colonne (`trace_column`) ?
- **Fiabilité** : le graphe est calculé par le code, sans LLM. Le LLM s'en sert ensuite pour juger si un impact est réel, en lisant le SQL de chaque étape.
- **Couverture** : environ 90 % des colonnes écrites ont une source identifiée (run du 24/11).
- **Lien avec la rétro-doc** : le graphe donne l'origine des colonnes comme un fait, au lieu de la faire deviner au LLM. Testé.
- **Usage** : dans le chat, pour l'instant.
- **Limite principale** : la justesse des liens n'est pas encore vérifiée par une relecture. Le PL/SQL (environ 18 % des opérations) n'est pas analysé.
- **Points ouverts** : fréquence de mise à jour du graphe (section 3).

Détail ci-dessous, une section par sujet. Code : `src/vivia/lineage/`.

## 1. Besoin

**Aujourd'hui, savoir ce qu'un changement va casser prend des jours et mobilise plusieurs personnes.**

Cas typique : une source change une colonne (nouvelles valeurs, nouveau format, colonne supprimée). Quels datamarts, quelles colonnes, quels projets sont touchés ?

Les moyens actuels ne suffisent pas :

- **`V_M_TRAC_DATA` et les tables du framework** déclarent quelles **tables** une opération lit, pas quelles **colonnes**. Une table touchée ne dit pas quelles colonnes en aval changent.
- **Saisie manuelle** : ces déclarations sont remplies à la main par les développeurs. Elles peuvent être incomplètes ou fausses.
- **Compréhension d'un flux** : sur une chaîne compliquée, un data engineer peut passer plusieurs jours à lire le SQL et à dessiner des schémas à la main.

**Exemple réel** : lors d'un incident récent, plusieurs jours ont été nécessaires pour comprendre l'impact. Il a fallu demander à plusieurs data analysts ce que ça changeait sur leurs projets. [à compléter : date, flux, durée]

**Ce que ça change** :

- **avant une mise en production** : la liste des colonnes impactées en minutes, au lieu d'une enquête ;
- **pendant un incident** : on remonte d'un chiffre faux jusqu'à la source et à l'opération en cause ;
- **pour la documentation** : un lineage calculé à partir du code exécuté, toujours aligné sur ce qui tourne réellement ;
- **pour la qualité des déclarations** : les écarts entre le SQL et `V_M_TRAC_DATA` montrent où la déclaration manuelle est fausse.

## 2. Fonctionnement

**Le code calcule les dépendances. Le LLM les lit et juge si l'impact est réel.**

Deux niveaux de lineage :

| Niveau | Un lien veut dire | Exemple |
| --- | --- | --- |
| Table (existant, déclaré à la main) | l'opération lit `S` pour écrire `T` | `SDESTG.CLIENT → SDETRG.P_TIERS` |
| Colonne (nouveau, calculé) | la valeur de `T.C` est calculée à partir de `S.X` | `SDESTG.CLIENT.NOM → SDETRG.P_TIERS.NOM` |

Le niveau colonne est le plus utile et le plus difficile. Pour chaque colonne écrite, le code suit son expression à travers les alias, sous-requêtes, `UNION`, `CASE` et jointures, jusqu'aux colonnes réellement lues. Puis il relie les opérations entre elles : on suit une colonne de la source jusqu'au datamart.

**Analyse d'impact, en trois temps** :

1. **Liste déterministe** : `find_impacts` donne toutes les colonnes en aval, niveau par niveau, avec l'opération qui fait chaque lien.
2. **Lecture du calcul** : pour chaque lien, `get_operation` montre le SQL de la transformation.
3. **Jugement du LLM** : il lit ces SQL et dit si la colonne est vraiment touchée. Exemple : une nouvelle valeur passe-t-elle un filtre, tombe-t-elle dans un `CASE` qui la remplace par une valeur par défaut ?

Le code garantit qu'aucune dépendance connue n'est oubliée. Le LLM aide à trier ce qui compte vraiment.

**Provenance** : dans l'autre sens, `trace_column` remonte d'une colonne de datamart jusqu'à ses sources. Utile pour expliquer un chiffre ou chercher l'origine d'un incident.

**Lien avec la rétro-doc** : la rétro-doc demande au LLM d'indiquer l'origine de chaque colonne. Sans graphe, il la déduit en lisant le SQL. Avec le graphe, l'origine est fournie comme un fait calculé, pour environ 90 % des colonnes. Le LLM n'a plus qu'à décrire la règle de calcul. Testé, à intégrer.

## 3. Architecture du pipeline

**Un traitement batch construit le graphe une fois. Les outils du chat et la rétro-doc le lisent ensuite.**

```mermaid
flowchart LR
  S1["V_M_OPERATION<br/>SQL des opérations"] --> B
  S2["ALL_VIEWS<br/>texte des vues"] --> B
  S3["ALL_TAB_COLUMNS<br/>dictionnaire Oracle"] --> B
  B["Calcul du graphe<br/>préparation du SQL, sqlglot<br/>batch, sans LLM"] --> G["Graphe colonne<br/>source vers cible, avec l'opération"]
  B --> I["Indicateurs<br/>couverture, PL/SQL, raccordement"]
  G --> U1["find_impacts<br/>aval : ce qui casse"]
  G --> U2["trace_column<br/>amont : l'origine"]
  G --> U3["Rétro-doc<br/>origine, comme fait"]
```

Le LLM n'intervient qu'après, dans le chat : il lit le graphe et le SQL de chaque lien pour juger l'impact.

**Le SQL du framework demande une préparation** avant d'être analysé (parseur open source sqlglot, dialecte Oracle) :

- **gabarits `#NOM#`** : remplacés par la table ou le schéma qu'ils désignent quand il est connu ;
- **syntaxe propre à Oracle ou au framework** retirée : `(+)` de jointure externe, préfixes `C0$`/`CX$` des tables de travail ;
- **`SELECT *` et `INSERT` sans liste de colonnes** : développés avec le dictionnaire Oracle ;
- **tables sans schéma** : résolues par convention (schéma TRG, puis vue INT, puis premier schéma trouvé).

**Indicateurs produits à chaque run** :

| Indicateur | Ce qu'il dit | Valeur au 24/11 |
| --- | --- | --- |
| Colonnes avec source | part des colonnes écrites dont on connaît au moins une origine | ~90 % |
| Opérations PL/SQL | ignorées volontairement, chaînes coupées | ~18 % |
| Raccordement | part des tables lues qu'une opération alimente : repère les chaînes coupées | [à compléter] |
| Sources hors `V_M_TRAC_DATA` | tables lues par le SQL mais non déclarées : déclaration incomplète ou erreur du parseur | [à compléter] |

**Mise à jour** : le graphe est une photo, datée du dernier run. Les outils affichent cette date. Deux options à trancher : relancer tout chaque nuit, ou ne recalculer que les opérations dont le SQL a changé.

## 4. Limites

**Le graphe dit « cette colonne vient de celle-là ». Il ne garantit pas encore que chaque lien est juste, et il ne voit pas tout.**

| Limite | Effet | Contournement |
| --- | --- | --- |
| Justesse non vérifiée | 90 % mesure la couverture, pas la justesse. Un lien peut exister et être faux, par exemple une table résolue vers le mauvais schéma | relecture d'un échantillon d'opérations par un data engineer, à faire |
| PL/SQL non analysé (~18 % des opérations) | les chaînes qui passent par du PL/SQL sont coupées | aucun pour l'instant |
| Colonnes de filtre ou de jointure | une colonne qui sert seulement à filtrer (`WHERE`, jointure) n'est pas un lien. Une nouvelle valeur dans cette colonne peut pourtant changer les lignes en aval | le LLM lit le SQL de chaque opération (`get_operation`) |
| Nature du calcul | le graphe dit « vient de », pas « copie », « somme » ou « règle » | `get_operation` sur le lien |
| Usages hors DWH | les requêtes des analystes, rapports et outils qui lisent les datamarts ne sont pas dans le graphe | à étudier |
| SQL dynamique, chargements hors framework | invisibles | aucun |
| Photo datée | une évolution ETL récente n'est pas vue avant le prochain run | relance régulière (section 3) |

La limite « usages hors DWH » est celle de l'incident cité en section 1 : l'outil liste les datamarts touchés, mais pas encore les projets des analystes qui les utilisent.
