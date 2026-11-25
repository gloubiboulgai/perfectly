# Optimisation de code

## En bref

- **Quoi** : améliorer le SQL des opérations ETL : performance, respect des standards d'écriture, mise en forme.
- **Répartition** : mise en forme et détection des écarts par des outils déterministes ; réécriture proposée par un LLM ; toute modification vérifiée par le code, puis relue par un data engineer.
- **Garde-fou** : aucune modification n'est appliquée automatiquement en acceptation ou en production. Le résultat est une proposition, livrée par le circuit habituel.
- **Aujourd'hui** : standards d'écriture et guide de performance rédigés (skill `oracle-elt`), parseur SQL disponible (celui du lineage). Rien n'est encore appliqué au code.
- **Bloquant** : exécuter des flux entiers, avec leurs tables intermédiaires, sans toucher à l'acceptation ni à la production, pour comparer résultats et durées.
- **Points ouverts** : environnement d'exécution, outil de format et de lint, périmètre de départ (section 3).

Standards et guide de performance : `src/openwebui/skills/oracle-elt/`.

## 1. Besoin

**Le SQL des opérations a été écrit par de nombreux développeurs sur plusieurs années. Certaines opérations sont lentes, et les styles diffèrent d'une opération à l'autre.**

- **Performance** : certaines opérations pèsent sur la fenêtre de chargement. [à compléter : exemples, durées]
- **Lisibilité** : des styles différents ralentissent la relecture, la maintenance et la prise en main par un nouvel arrivant.
- **Erreurs évitables** : certains motifs connus (conversion implicite, format de date absent, `INSERT` sans liste de colonnes) fonctionnent aujourd'hui mais dépendent de réglages ou de l'ordre des colonnes.
- **Revue manuelle** : vérifier ces points à la main sur des milliers d'opérations n'est pas réaliste.

Gains possibles, à confirmer par la mesure :

- des opérations plus rapides sur les flux les plus longs ;
- un code homogène, plus simple à relire et à faire évoluer ;
- des écarts aux standards repérés automatiquement plutôt qu'en revue.

## 2. Architecture envisagée

**Le code repère et classe les opérations, met en forme et détecte les écarts. Le LLM propose les réécritures que des règles ne savent pas faire. Le code vérifie chaque modification, un data engineer la relit.**

```mermaid
flowchart TD
  SQL["SQL des opérations<br/>V_M_OPERATION"] --> INV
  HIST["Historique d'exécution<br/>durées, volumes"] --> INV
  INV["1. Inventaire (code)<br/>opérations classées par priorité"] --> FMT
  INV --> LINT
  INV --> RW
  FMT["2. Mise en forme (code)"] --> V
  LINT["3. Standards (code)<br/>détection, correction des règles sûres"] --> V
  LINT -- "correction non sûre" --> RW
  RW["4. Réécriture (LLM)<br/>standards complexes, performance"] --> V
  V["5. Vérification (code)<br/>syntaxe, lineage, données, durée"] --> REV
  V -- "échec" --> RW
  REV["6. Revue (data engineer)<br/>puis livraison habituelle"]
```

### Qui fait quoi

| Type de modification | Détection | Correction | Preuve demandée |
| --- | --- | --- | --- |
| Mise en forme (indentation, casse, retours à la ligne) | code | code | arbre syntaxique identique avant/après |
| Standard simple (alias de table sans `AS`, format de date explicite, liste de colonnes dans un `INSERT`) | code | code si la règle est sûre, sinon LLM | lineage colonne identique, compilation |
| Standard de conception (CTE lisibles, jointures explicites, logique dupliquée) | code, en partie | LLM | lineage identique, comparaison des données |
| Performance (filtrer tôt, fonction sur une colonne de jointure, hint hérité) | historique d'exécution, règles, LLM | LLM | comparaison des données, mesure avant/après |

### 1. Inventaire (code)

- Toutes les opérations de `V_M_OPERATION`, avec leur durée et leurs volumes tirés de l'historique d'exécution du framework.
- Priorité performance : les opérations les plus longues, ou dont la durée augmente.
- Priorité standards : le nombre et la gravité des écarts détectés à l'étape 3.

### 2. Mise en forme (code, sans LLM)

- Un formateur applique la même présentation à tout le SQL.
- Les gabarits `#NOM#` du framework sont masqués avant et restitués après, à l'identique (même préparation que pour le lineage).
- Preuve : l'arbre syntaxique est identique avant et après. Une mise en forme ne change donc pas le résultat.

### 3. Standards (code, sans LLM)

- Chaque règle du standard devient une vérification automatique sur l'arbre syntaxique.
- Une règle sûre est corrigée par le code (par exemple : retirer `AS` devant un alias de table, développer un `SELECT *` avec le dictionnaire).
- Une règle dont la correction demande du jugement est envoyée à l'étape 4, avec l'écart détecté.
- Sortie : la liste des écarts par opération, utilisable aussi comme rapport de qualité.

### 4. Réécriture (LLM)

- Entrée : le SQL de l'opération, l'écart ou le problème de performance visé, les volumes, le standard et le guide de performance.
- Règles : changer le moins possible, garder les gabarits `#NOM#` à l'identique, rester sémantiquement identique (mêmes lignes, mêmes valeurs, mêmes doublons).
- Sortie : le SQL proposé, la liste des changements et les cas où le résultat pourrait différer (`NULL`, doublons, arrondis).

### 5. Vérification (code)

Du moins coûteux au plus coûteux ; une modification qui échoue à un niveau s'arrête là :

1. **Syntaxe** : le SQL se parse et compile.
2. **Structure** : le lineage colonne est identique avant et après (mêmes colonnes sources pour chaque colonne cible). Réutilise le parseur de l'analyse d'impact.
3. **Données** : les deux versions sont exécutées sur un environnement isolé ; comptage, somme de contrôle et différences ligne à ligne (`MINUS` dans les deux sens).
4. **Durée** : temps et lectures (`buffer_gets`) avant/après, sur le même environnement.

Les niveaux 3 et 4 demandent d'exécuter le flux entier : une opération lit souvent les tables intermédiaires écrites par les opérations précédentes.

### 6. Revue et livraison

- Un data engineer relit chaque proposition, avec les preuves de l'étape 5.
- La livraison passe par le circuit habituel (acceptation puis production). L'outil n'écrit jamais dans ces environnements.

## 3. État

**Les standards et le guide de performance sont rédigés, le parseur existe. L'outillage n'est pas construit, et la vérification sur les données attend un environnement d'exécution isolé.**

### Existe

- Standards d'écriture Oracle (dialecte, conversions, gabarits, motifs à éviter) et guide de performance, dans le skill `oracle-elt`. L'agent du chat s'en sert déjà pour proposer une optimisation, sans pouvoir l'exécuter.
- Méthode de non-régression (comptage, somme de contrôle, `MINUS`), dans le même skill.
- Parseur sqlglot avec la préparation du SQL du framework (gabarits, `(+)`, préfixes `C0$`/`CX$`), et lineage colonne : réutilisables pour les étapes 2, 3 et 5.

### Reste à faire

- **Environnement d'exécution** isolé, pour les niveaux 3 et 4 de la vérification. En attente des conseils d'un analyste développeur.
- **Standard** : faire valider par l'équipe les règles à appliquer, et lesquelles sont corrigées automatiquement.
- **Mise en forme et standards** : choisir l'outil, écrire les règles, mesurer le nombre d'écarts sur l'ensemble des opérations.
- **Inventaire** : lire l'historique d'exécution du framework et classer les opérations.
- **Réécriture** : brancher le LLM sur l'étape 5, d'abord sur quelques opérations lentes.

### Décisions

- **Environnement d'exécution** : schéma bac à sable, copie partielle des données, ou autre solution proposée par les analystes développeurs. Contrainte : aucune écriture en acceptation ni en production.
- **Outil de mise en forme et de lint** : sqlfluff (dialecte Oracle) ou des règles écrites avec sqlglot, déjà utilisé pour le lineage. À évaluer sur un échantillon d'opérations réelles.
- **Mise en forme à grande échelle** : reformater tout le code d'un coup, ou seulement les opérations modifiées. Un reformatage massif rend l'historique des modifications plus difficile à lire.
- **Périmètre de départ** : par exemple, le rapport d'écarts sur toutes les opérations, et la réécriture sur les 10 opérations les plus longues.

## 4. Limites

**Sans exécution, on peut prouver qu'une modification garde la même structure, pas qu'elle donne les mêmes données ni qu'elle est plus rapide.**

- **Pas d'exécution aujourd'hui** : sans environnement isolé, les niveaux 3 et 4 de la vérification sont impossibles. Une optimisation ne peut alors être qu'une hypothèse à mesurer.
- **Lineage identique ne veut pas dire résultat identique** : un filtre, une jointure ou un `NULL` traité autrement change les lignes sans changer le lineage. D'où la comparaison des données.
- **Données de test** : la comparaison ne vaut que pour les données utilisées. Des cas rares absents de l'environnement isolé ne sont pas couverts.
- **Performance dépendante de l'environnement** : volumes, statistiques et paramètres diffèrent de la production. Un gain mesuré hors production reste à confirmer après livraison.
- **PL/SQL** (environ 18 % des opérations) : non analysé par le parseur. Mise en forme et standards ne le couvrent pas.
- **Réécriture par le LLM** : elle peut changer le sens de façon subtile. Elle n'est jamais livrée sans les preuves de l'étape 5 et une relecture.
- **Risque du changement** : modifier un code qui fonctionne a un coût de test et de livraison, même pour un gain de lisibilité. Le périmètre doit le justifier.
