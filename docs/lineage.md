# Lineage : comprendre d'où viennent les données

Cette page explique les concepts. Les commandes et options sont dans le
[README](../README.md#lineage-sql).

## 1. Le problème

Dans le DWH, une colonne d'un datamart est le résultat d'une chaîne d'opérations SQL. La
source est copiée en SDA, transformée en SDE, exposée par des vues INT, puis agrégée en DMD.
Deux questions reviennent sans cesse :

- **Provenance** : d'où vient ce montant ? Quelles colonnes sources, transformées par quelles
  opérations ?
- **Impact** : si on modifie ou supprime cette colonne, qu'est-ce qui casse en aval ?

`V_M_TRAC_DATA` y répond en partie. Elle déclare quelles **tables** une opération lit, mais
pas quelles **colonnes**. Elle est aussi saisie à la main, donc elle peut être fausse ou
périmée. vivia calcule donc le lineage **à partir du SQL réellement exécuté** (`V_M_OPERATION`
et le texte des vues).

## 2. Les deux niveaux

| Niveau | Un lien veut dire | Exemple |
|---|---|---|
| Table | l'opération lit `S` pour écrire `T` | `SDESTG.CLIENT -> SDETRG.P_TIERS` |
| Colonne | la valeur de `T.C` est calculée à partir de `S.X` | `SDESTG.CLIENT.NOM -> SDETRG.P_TIERS.NOM` |

Le niveau colonne est beaucoup plus utile, et beaucoup plus difficile à calculer. Pour chaque
colonne écrite, il faut suivre son expression à travers les alias, les CTE, les sous-requêtes,
les `UNION`, les `CASE` et les jointures, jusqu'aux colonnes des tables réellement lues.

Exemple :

```sql
INSERT INTO SDETRG.P_TIERS (ID_TIERS, LIB_SEGMENT)
WITH seg AS (SELECT CD_SEG, LIBELLE FROM SDESTG.SEGMENT)
SELECT c.ID, NVL(s.LIBELLE, 'Inconnu')
FROM SDEINT.V_CLIENT c LEFT JOIN seg s ON s.CD_SEG = c.CD_SEG
```

donne :

```
SDEINT.V_CLIENT.ID       -> SDETRG.P_TIERS.ID_TIERS       valeur
SDESTG.SEGMENT.LIBELLE   -> SDETRG.P_TIERS.LIB_SEGMENT    valeur
SDEINT.V_CLIENT.CD_SEG   -> SDETRG.P_TIERS.*              jointure
SDESTG.SEGMENT.CD_SEG    -> SDETRG.P_TIERS.*              jointure
```

`'Inconnu'` est une constante : elle ne crée pas de lien dans le graphe, mais le rapport note
que `LIB_SEGMENT` reçoit `'Inconnu'`. Chaque lien a une **nature** :

- **valeur** : la valeur de la colonne cible est calculée à partir de la colonne source ;
- **filtre** : la colonne source choisit les lignes de la table cible. Elle est lue dans un
  `WHERE`, un `GROUP BY`, un `HAVING`, ou une sous-requête `EXISTS` / `IN`. Le lien va vers
  `TABLE.*`, toute la table. Lue dans une sous-requête d'une expression du `SELECT` (ou d'un
  `SET`), elle ne choisit que la valeur de cette colonne : le lien va vers la colonne ;
- **jointure** : de même, mais lue dans un `ON` (`MERGE ... ON` compris), ou dans une égalité
  entre deux tables d'un `WHERE` (`FROM A, B WHERE a.K = b.K(+)`, corrélation d'un `EXISTS`). Si `CD_SEG` change de
  format, la jointure ne trouve plus rien et toutes les lignes sont touchées ;
- **table** : un `SELECT *` sur une table hors dictionnaire (voir § 3). On sait quelle table
  alimente l'autre, pas quelles colonnes : le lien va de `SOURCE.*` vers `CIBLE.*`.

## 3. Comment c'est calculé

Le parseur est [sqlglot](https://github.com/tobymao/sqlglot) en dialecte Oracle. Avant
l'analyse, le SQL du framework est préparé :

- **Gabarits `#NOM#`** : masqués pour être lisibles par le parseur. Un gabarit qui nomme un
  schéma ou une table connue (`#DMDTRG#.#T#`) est remplacé par ce nom.
- **Bruit retiré** : `(+)` de jointure externe, précision des `INTERVAL`, préfixes `C0$`/`CX$`
  des tables de travail.
- **Le dictionnaire `ALL_TAB_COLUMNS`** sert à développer les `SELECT *` et à nommer les
  colonnes d'un `INSERT` sans liste de colonnes. Oracle range la i-ème expression dans la
  i-ème colonne. Un `SELECT` seul écrit par l'outil ETL, ou une vue, est rangé **par nom** (règle du
  moteur, vue sur un cas réel : alias dans un autre ordre que les colonnes de la cible),
  colonne par colonne : un alias qui nomme une colonne de la cible va dans cette colonne ; les
  autres expressions prennent la colonne de leur position si aucun alias ne l'a prise
  (supposition : le lien porte `par_position`, compté par le résumé). Après un `*` non
  développé (table inconnue), la position ne dit plus rien : seuls les alias comptent.
- **`*` non développé** : la table lue n'est pas dans le dictionnaire (schéma hors
  `SDA/SDE/DMD/SIN/SIG × STG/TRG/INT`, droits du compte, gabarit non résolu, db link, table créée puis
  supprimée par le flux). Si une colonne est nommée plus loin (`c.K` sur une CTE
  `SELECT * FROM T`), le lien va vers `T.K`. Sinon, repli au niveau table : `T.*` → `CIBLE.*`.
  Une table de travail qu'une autre opération remplit (`CREATE TABLE TMP_X AS SELECT ...`) est
  rattrapée par une seconde passe : elle entre au dictionnaire avec les colonnes que le corpus
  y écrit (sans schéma : celui où s'exécute l'opération qui l'écrit), et les opérations qui la
  lisent ou l'écrivent sont refaites. Les colonnes sont réunies sur tous les flux.
- **Tables sans schéma**, ou derrière un `#SCH#` inconnu : comme Oracle, dans le schéma où
  s'exécute le SQL. Pour une vue, c'est son schéma. Pour une opération, c'est le `*INT` de la
  zone de sa cible : une opération de `DMDINT.V_M_OPERATION` s'exécute dans DMDINT. La cible
  est `TARGET_SCHEMA.TARGET_TABLE` quand `TARGET_SCHEMA` est un vrai schéma, pas un gabarit, et
  la table écrite qui porte son nom est elle. Si la table n'est pas dans le schéma
  d'exécution, elle est **supposée**, la zone de l'opération d'abord, dans cet ordre :
  1. un `*TRG` qui porte la table ;
  2. pour une table lue, la vue `V_<table>`, puis `V_<table>$C`, `$V`, `$CV` d'un `*INT` ;
  3. sinon, tout schéma qui porte la table.

  Chaque supposition garde la table retenue et ses candidats, jusque dans `colonnes.csv`.
- **Tables sans droit** : le compte qui construit le graphe ne voit pas toujours la table
  (`SDETRG.T`), seulement ses vues d'interface (`SDEINT.V_T`, `V_T$C`...). Le texte d'une vue
  dit quelle table elle lit : cette table entre au dictionnaire avec les colonnes de la vue,
  `V_T` sans suffixe d'abord (elle expose toute la table). Le lignage garde ainsi le vrai nom,
  `SDETRG.T`, que le code lise la table ou une de ses vues, et l'opération qui la charge reste
  reliée à celles qui la lisent. Une table qu'aucune vue ne nomme avec son schéma, introuvable
  mais qualifiée, est en dernier recours supposée être une des vues de l'INT de sa zone ; un
  schéma écrit n'est jamais remplacé par un autre (`SDETRG.T` n'est pas `SDESTG.T`).

## 4. Du lineage d'une requête au graphe

Analysée seule, une opération ne donne qu'un saut. Pour suivre une colonne de la source au
datamart, il faut **relier les sauts**, et c'est le rôle du graphe :

```mermaid
flowchart LR
  A["V_M_OPERATION_ALL<br/>+ ALL_VIEWS.TEXT"] --> B["vivia-lineage-build<br/>(batch)"]
  D["ALL_TAB_COLUMNS"] --> B
  B --> C["artifacts/lineage/edges.csv<br/>source, cible, opération"]
  B --> P["report.jsonl<br/>une ligne par opération"]
  P --> V["vivia-lineage-coverage"]
  V --> R["summary.txt<br/>qualité du lineage"]
  C --> T["trace_column<br/>(vers l'amont)"]
  C --> I["find_impacts<br/>(vers l'aval)"]
```

- Les **vues** sont analysées comme des opérations, car leur texte est un `SELECT`. Une chaîne
  table → vue → opération → table se suit donc sans trou.
- Une **vue d'interface** (`SDEINT.V_T`, `V_T$C`, `$V`, `$CV`, dont le texte lit la table de même
  nom commun `SDETRG.T`) est ensuite **repliée sur sa table** : ce qui la lit lit directement
  `SDETRG.T`, et une colonne n'a qu'un nœud, que le code lise la table ou une de ses vues. Un
  filtre de la vue (`$C` : lignes courantes) devient un filtre de chaque opération qui la lit. Une
  vue que rien ne lit disparaît : sa table la représente. Les outils acceptent son nom et le
  lisent comme celui de la table, dans sa zone. Les autres vues restent des nœuds.
- Une **variante de table** (`SDATRG.T$V`, `T$C`, `T$CV`, quand `SDATRG.T` existe aussi) porte le
  nom de sa table, dans le rapport comme dans le graphe : un seul nœud pour les deux. L'analyse lit
  la variante avec ses propres colonnes ; le nom change après. Un lien de la table vers sa variante
  (la variante chargée depuis sa table) disparaît, ce n'est pas une boucle « T lit T ».
- Chaque nom est mis sous la forme `SCHEMA.TABLE.COLONNE`. Une même colonne doit avoir le même
  nom dans toutes les opérations, sinon les sauts ne se relient pas.
- `trace_column` et `find_impacts` parcourent le graphe niveau par niveau. Les boucles des
  chargements incrémentaux (T lit T) ne sont développées qu'une fois. Chaque saut nomme son
  opération : `get_operation(flux, n°)` montre le SQL de la transformation.
- Un noeud `TABLE.*` est développé en toutes les colonnes de la table. Un filtre sur
  `CLIENT.STATUT` touche donc `P_TIERS.*`, puis tout ce que les colonnes de `P_TIERS`
  alimentent. Une colonne d'une table connue seulement au niveau table passe par `TABLE.*`.
  La sortie des outils sépare les deux :
  - **valeurs touchées** (ou, vers l'amont, **origines des valeurs**) : chemins faits de liens
    de valeur et de niveau table, niveau par niveau ;
  - **lignes touchées** : les tables que la colonne filtre ou joint, avec l'opération, puis les
    tables qu'elles alimentent. Vers l'amont, la partie **filtres** liste les colonnes qui
    choisissent les lignes des tables du chemin.

  La partie lignes, courte, est toujours affichée ; c'est la partie valeurs qui est coupée si
  la réponse est trop longue.
- L'utilisateur voit les liens de valeur en **graphe de colonnes** (`SCHEMA.TABLE.COLONNE`),
  avec le tableau de tous les liens (filtres, chaîne, flux, opération) à côté. Le graphe se
  replie pour rester lisible : les colonnes d'une table, puis les tables d'une zone, se
  déplient au clic ou par la recherche. Les colonnes recopiées telles quelles (même nom que
  leur seule source, une seule colonne alimentée : STG → TRG) peuvent être masquées,
  remplacées par un lien en pointillé. Survoler ou cliquer une colonne montre tout son chemin.

Le graphe est une photo : il date du dernier run complet de `vivia-lineage-build`, et les
outils affichent cette date. Il faut le relancer après des évolutions ETL, idéalement toutes
les nuits.

## 5. Lire le résumé de `vivia-lineage-coverage`

| Indicateur | Ce qu'il dit |
|---|---|
| `ok` / `vide` / `sans_cible` / `erreur` | ce que donne chaque opération : des liens, aucun lien (`DELETE`, constantes), pas de table cible connue, échec du parseur |
| `non_analysable:plsql` | blocs `BEGIN…END`, ignorés exprès (voir les limites) |
| colonnes **avec source** | part des colonnes écrites dont on a trouvé au moins une colonne d'origine par un lien de valeur. C'est le chiffre principal (≈ 90 % au 24/11) |
| **derrière un `*`** | colonnes sans source précise dans une opération qui a un lien de niveau table : elles viennent peut-être du `*` non développé |
| **sans source** | par opération : constantes, colonnes que l'opération n'écrit pas (`UPDATE` partiel), ou échec partiel |
| état par colonne (`colonnes.csv`) | sur tout le graphe, chaque colonne avec sa raison si elle n'a pas de source : `auto_alimentee` (sa seule source est elle-même, T.A ← T.A : historisation, premier chargement hors corpus ; le détail liste les opérations non analysées de la table), `source_partielle` (une source, mais une opération de sa table n'est pas analysée et l'écrit peut-être aussi), `derriere_etoile` (table du `*` hors dictionnaire), `constante` (`SYSDATE`, `#PNDATE#`… : normal), `non_resolue` (expression non suivie, à surveiller), `echec` (une opération de la table n'a pas été analysée), `non_ecrite` (aucune opération ne l'écrit : DEFAULT ou NULL) |
| **chaînes complètes** | par zone, DMD d'abord : part des colonnes dont chaque branche, en remontant, arrive en SDATRG ou SDAINT (la donnée brute) ou sur une constante. Toute autre table lue que rien n'écrit, STG compris (table de travail d'un flux), coupe la chaîne. Une colonne qui ne lit qu'elle-même (T.A ← T.A, sans autre source) la coupe aussi. Sinon, la `rupture` dit où la chaîne casse et pourquoi, et dans quelle chaîne ETL ; les ruptures qui coupent le plus de chaînes sont à corriger d'abord |
| **filtres compris** | la même chaîne, en remontant aussi les colonnes qui choisissent les lignes (WHERE, jointure, GROUP BY) de chaque table du chemin. Une colonne de filtre que le parseur ne suit pas coupe la chaîne (`filtre non suivi`) au lieu d'être perdue |
| **par chaîne ETL** (`chaines_etl.csv`) | sur les colonnes des tables qu'écrit la chaîne : opérations non analysées, part avec une origine, `complete` (chaîne propre : jusqu'aux tables qu'elle lit sans les écrire, dont elle répond), `bout_en_bout` (jusqu'en SDATRG/SDAINT), avec et sans filtres ; `coupee_par` dit dans quelles chaînes ETL casse le bout en bout, `amont` les chaînes qu'elle lit (à travers les vues), `entrees_orphelines` les tables qu'elle lit et que rien n'écrit |
| **suppositions** | une table nommée sans schéma, absente du schéma où s'exécute l'opération : choisie parmi des candidats (zone de l'opération d'abord). `seul_candidat` : un seul possible ; `oui` : plusieurs, le lien peut être faux. Chaque colonne dit si sa chaîne en contient, et lesquelles |
| évolution | `metrics.json` garde les chiffres de tête ; le résumé donne ce qui a changé depuis le run précédent |
| liens **filtre** / **niveau table** | nombre de liens de chaque nature dans le graphe |
| colonnes `DL_` | colonnes techniques de chargement, comptées à part |
| **raccordement** | part des tables lues qu'une opération ou une vue alimente. Une table lue que rien n'écrit est soit la donnée brute (SDATRG, SDAINT), soit une **chaîne coupée** |
| écarts avec `V_M_TRAC_DATA` (`trac_ecarts.csv`) | par cible, toutes ses opérations ensemble, avec les chaînes ETL qui l'écrivent (à filtrer pour une chaîne), une ligne `ok` par cible sans écart : table lue non déclarée (déclaration incomplète ou erreur du parseur), déclarée non lue (déclaration périmée, ou lue par une opération non analysée), cible absente de TRAC, cible déclarée sans opération |

Attention : « avec source » mesure la **couverture**, pas la **justesse**. Une source peut être
trouvée et fausse, par exemple une table ambiguë résolue vers le mauvais schéma : ces cas
sont marqués `suppose = oui` dans `colonnes.csv`, avec leurs candidats. Pour le reste, seule
une relecture par échantillon (`sample/`) mesure la justesse, et elle n'a pas été faite.

## 6. Limites

| Limite | Effet | Contournement |
|---|---|---|
| PL/SQL (`BEGIN…END`, `EXECUTE IMMEDIATE`) | ≈ 18 % des opérations ignorées, les chaînes qui y passent sont coupées | aucun pour l'instant |
| Filtres au niveau table | un lien `filtre` ou `jointure` touche toute la table cible, sans dire quelle condition (sauf dans une sous-requête du `SELECT` : la colonne seule) | `get_operation` pour lire la condition |
| `*` non développé | lien de niveau table : on ne sait pas quelles colonnes (sauf table remplie par le corpus : seconde passe) | ajouter la table au dictionnaire (schéma, droits) |
| Nature de la transformation | le graphe dit « vient de », pas « copie », « somme » ou « règle » | `get_operation` sur le saut |
| Table nommée sans schéma, absente du schéma d'exécution | supposée parmi des candidats (zone de l'opération d'abord), peut tomber à côté ; marquée `suppose` avec ses candidats | qualifier la table dans le SQL ; synonymes Oracle (`ALL_SYNONYMS`) à ajouter si les suppositions sont nombreuses |
| Gabarit de requête (`#WHERE_CLAUSE#`) | non analysable | aucun |
| SQL dynamique, procédures, chargements hors framework | invisibles | aucun |
| Colonne que sqlglot ne sait pas suivre (`UNION` aux branches nommées différemment, `COUNT(*)`) | cette colonne est `non_resolue`, les autres sont gardées | aucun |

## 7. À quoi ça sert

- **Expliquer un chiffre** : un utilisateur demande d'où vient un montant. `trace_column`
  donne la chaîne complète, `get_operation` le calcul de chaque étape.
- **Préparer une évolution** : avant de modifier ou supprimer une colonne source,
  `find_impacts` liste tout ce qui en dépend, jusqu'aux datamarts.
- **Exigences réglementaires (BCBS 239)** : la banque doit pouvoir montrer l'origine de ses
  données de risque. Un lineage calculé à partir du code exécuté se défend mieux qu'une
  déclaration manuelle.
- **Gouvernance** : les écarts entre le SQL et `V_M_TRAC_DATA` signalent une documentation
  périmée.
- **Documentation** : la rétro-doc ([retrodoc.md](retrodoc.md)) peut reprendre l'origine des
  colonnes depuis le graphe au lieu de la faire deviner au LLM.

## 8. Où est le code

| Fichier | Rôle |
|---|---|
| `src/vivia/lineage/__init__.py` | préparation du SQL, résolution des tables, lineage d'un script (`lineage()`) |
| `src/vivia/lineage/graph.py` | lecture du graphe, résolution d'un nom de colonne, parcours, texte des outils |
| `src/vivia/lineage/build.py` | batch sur toutes les opérations et vues : `report.jsonl`, `edges.csv` |
| `src/vivia/lineage/coverage.py` | couverture lue dans `report.jsonl` : pré-vol, résumé, `colonnes.csv` (état, chaîne, suppositions), `trac_ecarts.csv`, `metrics.json`, échecs, échantillon |
| `src/vivia/tools/lineage/` | outils MCP `trace_column`, `find_impacts` |
