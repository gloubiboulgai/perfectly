# Analyse d'impact

## En bref

- **Quoi** : répondre à « si ceci change ou casse dans le DWH, qu'est-ce qui est touché, et qui prévenir ? ».
- **Cas prioritaires** : changement d'une source, modification d'une opération avant mise en production, décommissionnement d'une table ou d'une colonne.
- **Cas à étudier** : flux en échec ou en retard, chiffre faux à remonter, rapports Tableau touchés.
- **Méthode** : le code liste ce qui est touché à partir des dépendances, sans LLM. Le LLM lit le SQL concerné, aide à juger si l'impact est réel et rédige le rapport.
- **Brique principale** : le graphe colonne, calculé à partir du SQL exécuté (environ 90 % des colonnes écrites ont une source). Sa justesse n'est pas encore vérifiée.
- **Points ouverts** : accès aux classeurs Tableau, état d'exécution des flux, mise à jour du graphe (section 3).

Code : `src/vivia/lineage/`. Lineage colonne en détail : [lineage.md](lineage.md).

## 1. Besoin

**Savoir ce qu'un changement va casser prend aujourd'hui des jours et mobilise plusieurs personnes.**

- **`V_M_TRAC_DATA`** déclare quelles tables une opération lit, pas quelles colonnes. Elle est remplie à la main et peut être incomplète.
- **Lecture du SQL** : sur une chaîne compliquée, un data engineer peut passer plusieurs jours à lire le SQL et à dessiner des schémas.
- **Consommateurs hors DWH** : les rapports qui lisent les datamarts ne sont pas visibles depuis le DWH. Il faut demander aux analystes ce qui les concerne.
- **Exemple réel** : lors d'un incident récent, plusieurs jours ont été nécessaires pour comprendre l'impact, en interrogeant plusieurs data analysts. [à compléter : date, flux, durée]

Cas d'usage :

| # | Déclencheur | Question | Priorité |
| --- | --- | --- | --- |
| 1 | Changement d'une source (colonne supprimée, type ou format changé, nouvelle valeur) | Quelles colonnes et quels datamarts en aval ? La nouvelle valeur est-elle bien traitée ? | prioritaire |
| 2 | Modification d'une opération avant mise en production | Quelles colonnes en aval voient leur calcul changer ? | prioritaire |
| 3 | Décommissionnement | Cette table ou cette colonne sert-elle encore ? | prioritaire |
| 4 | Flux en échec ou en retard | Quelles tables et quels datamarts ne seront pas à jour ? | à étudier |
| 5 | Chiffre faux détecté | D'où vient l'erreur, qu'a-t-elle touché d'autre, que recharger ? | à étudier |
| 6 | Rapports Tableau | Quels classeurs lisent les colonnes touchées ? Qui prévenir ? | à étudier |

Gains attendus :

- **Avant une mise en production** : la liste des colonnes touchées en minutes, au lieu d'une enquête.
- **Pendant un incident** : remonter d'un chiffre faux jusqu'à la source et à l'opération en cause.
- **Ménage** : repérer les tables et colonnes que plus rien ne lit.
- **Qualité des déclarations** : les écarts entre le SQL et `V_M_TRAC_DATA` montrent où la déclaration manuelle est fausse.

## 2. Architecture

**Le code collecte les dépendances en batch et les combine en questions types, sans LLM. Le LLM lit le SQL des liens trouvés, aide à juger l'impact réel et rédige le rapport.**

```mermaid
flowchart TD
  OP["V_M_OPERATION, ALL_VIEWS<br/>SQL des opérations et des vues"] --> GC
  DIC["ALL_TAB_COLUMNS<br/>colonnes des tables"] --> GC
  GC["Graphe colonne (code, batch)"] --> Q
  TRAC["V_M_TRAC_DATA<br/>dépendances entre flux"] --> Q
  EXE["État d'exécution des flux<br/>(à étudier)"] -.-> Q
  TWB["Classeurs Tableau .twb<br/>(à étudier)"] -.-> Q
  Q["Questions types (code)<br/>liste de ce qui est touché"] --> J
  J["Jugement et rapport (LLM)<br/>lit le SQL, dit qui prévenir"] --> R["Rapport d'impact"]
```

### Données de dépendances

- **Graphe colonne** (existe) : le SQL des opérations et des vues est analysé par sqlglot (dialecte Oracle), après préparation (gabarits `#NOM#`, `(+)`, préfixes `C0$`/`CX$`, `SELECT *` développés, tables sans schéma résolues par convention). Sortie : une arête par lien colonne source → colonne cible, avec le flux, l'opération et la nature du lien (`artifacts/lineage/edges.csv`). Nature : **valeur** (la cible est calculée à partir de la source), **filtre** (la source choisit les lignes de toute la table cible : `WHERE`, jointure, `GROUP BY`, `EXISTS`) ou **niveau table** (un `SELECT *` sur une table hors dictionnaire : on sait quelle table alimente l'autre, pas quelles colonnes). C'est une photo datée du dernier run.
- **Dépendances entre flux** (existe) : `V_M_TRAC_DATA` donne, par chaîne, les tables lues et écrites. Niveau table, déclaré à la main.
- **Valeurs des colonnes** (existe) : `list_distinct_values`, pour vérifier si une nouvelle valeur est déjà connue.
- **État d'exécution des flux** (à étudier) : flux en échec, en retard, date du dernier chargement. Source à identifier dans le framework.
- **Usages Tableau** (à étudier) : un classeur `.twb` est un fichier XML qui décrit ses connexions (schéma, tables) et son SQL personnalisé. Le code peut en extraire les tables et colonnes lues, avec le même parseur pour le SQL personnalisé. Un `.twbx` est une archive qui contient un `.twb`.

### Questions types (code, sans LLM)

1. **Changement d'une source** : `find_impacts` depuis la colonne, toutes les colonnes en aval, niveau par niveau, avec l'opération de chaque lien.
2. **Modification d'une opération** : le lineage de l'ancienne et de la nouvelle version est comparé. On obtient les colonnes ajoutées, supprimées, ou dont les sources changent, puis `find_impacts` sur ces colonnes. Un calcul peut changer sans changer le lineage : le LLM lit alors la différence de SQL.
3. **Décommissionnement** : une table ou une colonne est candidate si aucune opération ni aucune vue ne la lit, et, une fois les usages Tableau connus, aucun classeur. Le résultat est une liste de candidats, jamais une suppression.
4. **Flux en échec** : les flux qui lisent, directement ou en cascade, les tables écrites par le flux en échec (`V_M_TRAC_DATA`), et les datamarts qu'ils alimentent.
5. **Chiffre faux** : `trace_column` jusqu'aux sources, puis `find_impacts` depuis la source suspecte, pour voir tout ce qu'elle alimente.
6. **Rapports Tableau** : pour les colonnes touchées aux cas 1 à 5, les classeurs qui les lisent.

### Jugement et rapport (LLM, dans le chat)

- Pour chaque lien, `get_operation` donne le SQL de la transformation.
- Le LLM dit si la colonne est vraiment touchée. Exemple : une nouvelle valeur passe-t-elle un filtre, tombe-t-elle dans un `CASE` qui la remplace par une valeur par défaut ?
- Il rédige le rapport : ce qui est touché, avec quel degré de certitude, les opérations à relire, qui prévenir.
- Le code garantit qu'aucune dépendance connue n'est oubliée. Le LLM aide à trier ce qui compte.
- La méthode (qualifier, lister, juger chaque étape, vérifier sur les données, rapporter) est le skill Open WebUI `analyse-impact` : `src/openwebui/skills/analyse-impact/SKILL.md`.

### Autres usages du graphe colonne

- **Rétro-doc** : l'origine de chaque colonne, donnée comme un fait au lieu d'être déduite par le LLM.
- **Optimisation de code** : vérifier qu'une réécriture garde le même lineage.

## 3. État

**Le graphe colonne et ses outils existent : le cas 1 est utilisable, les cas 2 et 3 en découlent avec peu de code. Les cas 4 à 6 demandent des données pas encore collectées.**

### Existe

- Calcul du graphe en batch (`vivia-lineage-build`), sur les opérations et les vues.
- Outils `find_impacts`, `trace_column`, `get_operation` et `list_distinct_values`, utilisables dans le chat.
- Indicateurs au 24/11 : colonnes avec source, environ 90 % ; opérations PL/SQL ignorées, environ 18 %.
- Origine des colonnes pour la rétro-doc : testée.
- Décision par chaîne après une source cassée (vérifier, recharger, dépiler) : méthode du skill `analyse-impact` (`references/chaines.md`), notée sans juge par le bench (`benchmark_questions/decision/`).

### Reste à faire

- **Cas 2** : comparer le lineage de deux versions d'une opération.
- **Cas 3** : lister les tables et colonnes que rien ne lit.
- **Justesse du graphe** : relire un échantillon d'opérations avec un data engineer.
- **Rétro-doc** : intégrer l'origine des colonnes comme fait.
- **Indicateurs** : mesurer le raccordement et les sources hors `V_M_TRAC_DATA`. [à compléter]
- **Section 1** : compléter l'exemple réel.

### Décisions

- **Rapports Tableau (cas 6)** : comment accéder aux fichiers `.twb` (export du serveur Tableau ou dossier partagé). Commencer par un échantillon de classeurs.
- **Flux en échec (cas 4)** : on part du principe que la supervision actuelle ne répond pas à cette question. Source de l'état d'exécution à identifier.
- **Chiffre faux (cas 5)** : savoir depuis quand l'erreur existe demande l'historique des chargements. À étudier.
- **Mise à jour du graphe** : relancer tout chaque nuit, ou recalculer seulement les opérations dont le SQL a changé.
- **PL/SQL** : le laisser hors périmètre, ou l'analyser.

## 4. Limites

**Le code liste les dépendances qu'il connaît. Il ne garantit pas encore que chaque lien est juste, et il ne voit pas tout.**

- **Justesse non vérifiée** : 90 % mesure la couverture du graphe, pas sa justesse. Un lien peut exister et être faux, par exemple une table résolue vers le mauvais schéma.
- **PL/SQL non analysé** (environ 18 % des opérations) : les chaînes qui passent par du PL/SQL sont coupées.
- **Filtres au niveau table** : une colonne de filtre ou de jointure touche toute la table cible. Le graphe ne dit pas quelle condition ni quelles lignes : le LLM le lit dans le SQL (`get_operation`).
- **`*` non développé** : sur une table hors dictionnaire, le lien reste au niveau table, sans le détail des colonnes.
- **Nature du calcul** : le graphe dit « vient de », pas « copie », « somme » ou « règle ». Le détail est dans `get_operation`.
- **Décommissionnement** : « rien ne la lit » ne vaut que pour ce qui est connu (SQL du framework, vues, Tableau une fois intégré). Les requêtes d'analystes, autres outils et exports restent invisibles : la liste est à confirmer avant toute suppression.
- **Dépendances entre flux déclarées à la main** : le cas 4 hérite des erreurs de `V_M_TRAC_DATA`.
- **SQL dynamique, chargements hors framework** : invisibles.
- **Photo datée** : une évolution ETL récente n'est vue qu'au run suivant du graphe.
