# Analyse d'impact

## En bref

- **Quoi** : un graphe qui relie chaque colonne du DWH à ses colonnes sources, calculé à partir du SQL exécuté (opérations ETL et vues).
- **Deux questions** : qu'est-ce qui dépend de cette colonne (`find_impacts`) ? D'où vient-elle (`trace_column`) ?
- **Méthode** : le code calcule le graphe en batch, sans LLM. Dans le chat, le LLM lit le SQL de chaque lien et aide à juger si l'impact est réel.
- **Couverture** : environ 90 % des colonnes écrites ont une source identifiée (run du 24/11). La justesse des liens n'est pas encore vérifiée.
- **Lien avec la rétro-doc** : le graphe fournit l'origine des colonnes comme un fait. Testé, pas encore intégré.
- **Points ouverts** : fréquence de mise à jour du graphe, PL/SQL non analysé (section 3).

Code : `src/vivia/lineage/`. Concepts détaillés : [lineage.md](lineage.md).

## 1. Besoin

**Savoir ce qu'un changement de source va casser prend aujourd'hui des jours et mobilise plusieurs personnes.**

Cas typique : une source change une colonne (nouvelles valeurs, nouveau format, colonne supprimée). Quels datamarts, quelles colonnes, quels projets sont touchés ?

- **`V_M_TRAC_DATA`** déclare quelles tables une opération lit, pas quelles colonnes. Une table touchée ne dit pas quelles colonnes changent en aval.
- **Saisie manuelle** : ces déclarations sont remplies par les développeurs. Elles peuvent être incomplètes ou fausses.
- **Lecture du SQL** : sur une chaîne compliquée, un data engineer peut passer plusieurs jours à lire le SQL et à dessiner des schémas.
- **Exemple réel** : lors d'un incident récent, plusieurs jours ont été nécessaires pour comprendre l'impact, en interrogeant plusieurs data analysts. [à compléter : date, flux, durée]

Deux niveaux de lineage :

| Niveau | Un lien veut dire | Exemple |
| --- | --- | --- |
| Table (existant, déclaré à la main) | l'opération lit `S` pour écrire `T` | `SDESTG.CLIENT → SDETRG.P_TIERS` |
| Colonne (nouveau, calculé) | la valeur de `T.C` est calculée à partir de `S.X` | `SDESTG.CLIENT.NOM → SDETRG.P_TIERS.NOM` |

Gains attendus :

- **Avant une mise en production** : la liste des colonnes impactées en minutes, au lieu d'une enquête.
- **Pendant un incident** : on remonte d'un chiffre faux jusqu'à la source et à l'opération en cause.
- **Documentation** : un lineage calculé à partir du code exécuté, toujours aligné sur ce qui tourne.
- **Qualité des déclarations** : les écarts entre le SQL et `V_M_TRAC_DATA` montrent où la déclaration manuelle est fausse.

## 2. Architecture

**Un batch calcule le graphe colonne à partir du SQL, sans LLM. Les outils du chat et la rétro-doc le lisent.**

```mermaid
flowchart TD
  S1["V_M_OPERATION<br/>SQL des opérations"] --> B
  S2["ALL_VIEWS<br/>texte des vues"] --> B
  S3["ALL_TAB_COLUMNS<br/>colonnes des tables"] --> B
  B["1. Calcul du graphe (code, batch)<br/>préparation du SQL, sqlglot"] --> G["Graphe colonne<br/>source → cible, avec l'opération"]
  B --> I["Indicateurs<br/>couverture, PL/SQL, raccordement"]
  G --> U1["2. find_impacts<br/>aval : ce qui dépend de la colonne"]
  G --> U2["2. trace_column<br/>amont : d'où vient la colonne"]
  G --> RD["3. Rétro-doc<br/>origine des colonnes, comme fait"]
```

### 1. Calcul du graphe (code, batch, sans LLM)

Entrée : SQL des opérations (`V_M_OPERATION`), texte des vues (`ALL_VIEWS`), colonnes des tables (`ALL_TAB_COLUMNS`).

- **Préparation du SQL** avant analyse (parseur sqlglot, dialecte Oracle) :
  - gabarits `#NOM#` remplacés par la table ou le schéma qu'ils désignent, quand il est connu ;
  - syntaxe propre à Oracle ou au framework retirée : `(+)` de jointure externe, préfixes `C0$`/`CX$` des tables de travail ;
  - `SELECT *` et `INSERT` sans liste de colonnes développés avec les colonnes des tables ;
  - tables sans schéma résolues par convention : schéma TRG, puis vue INT, puis premier schéma trouvé.
- **Analyse** : pour chaque colonne écrite, le code suit son expression à travers les alias, sous-requêtes, `UNION`, `CASE` et jointures, jusqu'aux colonnes lues. Puis il relie les opérations entre elles.
- **Sortie** : une arête par lien source → cible, avec la chaîne, le flux et l'opération (`artifacts/lineage/edges.csv`). Le graphe est une photo datée du run.
- **Indicateurs** à chaque run :
  - colonnes avec source : part des colonnes écrites dont on connaît au moins une origine ;
  - opérations PL/SQL : ignorées, donc chaînes coupées ;
  - raccordement : part des tables lues qu'une opération alimente ;
  - sources hors `V_M_TRAC_DATA` : tables lues par le SQL mais non déclarées (déclaration incomplète ou erreur du parseur).

### 2. Parcours du graphe (outils MCP)

- `find_impacts` : vers l'aval, toutes les colonnes touchées, niveau par niveau, avec l'opération de chaque lien.
- `trace_column` : vers l'amont, d'une colonne de datamart jusqu'à ses sources.
- Les outils affichent la date du graphe.

### 3. Origine des colonnes pour la rétro-doc

- L'origine de chaque colonne est donnée à la rétro-doc comme un fait calculé. Le LLM de la rétro-doc n'a plus qu'à décrire la règle de calcul.

### Usage : une analyse d'impact en 3 temps

1. **Lister** (code) : `find_impacts` donne toutes les colonnes en aval de la colonne qui change.
2. **Lire le calcul** : pour chaque lien, `get_operation` montre le SQL de la transformation.
3. **Juger** (LLM, dans le chat) : le LLM lit ces SQL et dit si la colonne est vraiment touchée. Exemple : une nouvelle valeur passe-t-elle un filtre, tombe-t-elle dans un `CASE` qui la remplace par une valeur par défaut ?

Le code garantit qu'aucune dépendance connue n'est oubliée ; le LLM aide à trier ce qui compte. Dans l'autre sens, `trace_column` sert à expliquer un chiffre ou à chercher l'origine d'un incident.

## 3. État

**Le graphe et les outils existent et couvrent environ 90 % des colonnes. La vérification de la justesse et l'intégration à la rétro-doc restent à faire.**

### Existe

- Calcul du graphe en batch (`vivia-lineage-coverage`), sur les opérations et les vues.
- Outils `find_impacts`, `trace_column` et `get_lineage`, utilisables dans le chat.
- Indicateurs au 24/11 : colonnes avec source, environ 90 % ; opérations PL/SQL ignorées, environ 18 %.
- Origine des colonnes pour la rétro-doc : testée.

### Reste à faire

- **Justesse** : relire un échantillon d'opérations avec un data engineer.
- **Rétro-doc** : intégrer l'origine des colonnes comme fait.
- **Indicateurs** : mesurer le raccordement et les sources hors `V_M_TRAC_DATA`. [à compléter]
- **Usages hors DWH** : étudier comment repérer les requêtes des analystes et les rapports qui lisent les datamarts.
- **Section 1** : compléter l'exemple réel.

### Décisions

- **Mise à jour du graphe** : relancer tout chaque nuit, ou recalculer seulement les opérations dont le SQL a changé.
- **PL/SQL** : le laisser hors périmètre, ou l'analyser. Aucun contournement aujourd'hui.

## 4. Limites

**Le graphe dit « cette colonne vient de celle-là ». Il ne garantit pas encore que chaque lien est juste, et il ne voit pas tout.**

- **Justesse non vérifiée** : 90 % mesure la couverture, pas la justesse. Un lien peut exister et être faux, par exemple une table résolue vers le mauvais schéma.
- **PL/SQL non analysé** (environ 18 % des opérations) : les chaînes qui passent par du PL/SQL sont coupées.
- **Colonnes de filtre ou de jointure** : une colonne qui sert seulement à filtrer (`WHERE`, jointure) n'est pas un lien. Une nouvelle valeur peut pourtant changer les lignes en aval. Le LLM le voit en lisant le SQL (`get_operation`).
- **Nature du calcul** : le graphe dit « vient de », pas « copie », « somme » ou « règle ». Le détail est dans `get_operation`.
- **Usages hors DWH** : les requêtes des analystes, rapports et outils qui lisent les datamarts ne sont pas dans le graphe. C'est la limite de l'incident cité en section 1.
- **SQL dynamique, chargements hors framework** : invisibles.
- **Photo datée** : une évolution ETL récente n'est vue qu'au run suivant.
