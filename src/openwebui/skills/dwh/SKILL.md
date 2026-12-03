---
name: dwh
description: Connaissance du data warehouse : zones et schémas, conventions de nommage, framework ELT (chaînes, flux, opérations), métadonnées du schéma SQMINT, dépendances, exécution et logs, requêtes types. À charger avant d'explorer le DWH ou de répondre sur une table, une colonne, un flux ou une chaîne.
---

# Le data warehouse

Data warehouse bancaire sur Oracle AI Database 26ai, alimenté par un ELT maison écrit en SQL et
PL/SQL. Il a 15 à 25 ans : les noms sont trompeurs, les conventions ont changé, les
commentaires du dictionnaire sont vides à 99 % et les statistiques Oracle aussi. On lit tout
avec un compte en lecture seule : `SELECT` uniquement.

Ce skill dit ce qui est établi. Une ligne marquée **[à confirmer]** vient de la base de test ou
d'une déduction ; une section **[à compléter]** attend d'être remplie.

## 1. Zones et schémas

Un schéma de données = une **zone** + un **type** : `SDATRG`, `SDEINT`, `DMDSTG`…

| Zone | Rôle |
|---|---|
| **SDA** | sources applicatives : copie fidèle du système source, la donnée brute |
| **SDE** | sources enrichies : données nettoyées et historisées, prêtes à être réutilisées. Tables **P_** préparatoires, pérennes, avec tout l'historique |
| **DMD** | data marts, modèle de consommation BI : tables de fait (`F_`), de dimension (`D_`) et tables **W_** (« wide », larges et dénormalisées) |
| **SIN** | zone des rapop |
| **SIG** | interfaces |

| Type | Contenu |
|---|---|
| **STG** | staging : tables de travail d'un flux, transit technique, écrasées à chaque run |
| **TRG** | target : tables cibles stables de la zone, écrites par les opérations |
| **INT** | interface : **uniquement des vues**, ce que la zone expose à la zone suivante |

La donnée circule : source → `SDATRG` → `SDAINT` → SDE (`SDESTG`, `SDETRG`, `SDEINT`) → DMD
(`DMDSTG`, `DMDTRG`, `DMDINT`). Une zone lit la zone précédente **par ses vues INT**, pas par
ses tables TRG.

**SQMINT** n'est pas une zone de données : c'est le schéma qui agrège les métadonnées du
framework de toutes les zones (section 4).

## 2. Conventions de nommage

**Une table et ses vues partagent un nom commun.** Dans un `*INT`, la vue `V_X` expose la table
`X` du `*TRG` de la même zone, et ses variantes `V_X$C`, `V_X$V`, `V_X$CV` aussi (sens des
suffixes : [à compléter]). `SDEINT.V_P_TIERS$C` et `SDETRG.P_TIERS` parlent donc de la même
table, `P_TIERS`. Hors d'un `*INT`, un nom qui commence par `V_` est une table comme une autre
(`SDATRG.V_X` est la table `V_X`).

**Tables de travail** : `C0$X` et `CX$X` sont des tables de travail du framework pour la table
`X`.

**Le framework nomme les tables sans schéma** (`TARGET_TABLE`, `SOURCE_NAME`, `TARGET_NAME`) :
toujours par le nom commun, sans `V_` ni `$C`. Un même nom peut exister dans plusieurs schémas
(une table STG dans `SDESTG` et `DMDSTG`, une table de métadonnées dans `SDETRG` et `DMDTRG`) :
ne jamais choisir un schéma au hasard, le dire et demander ou vérifier.

**Colonnes** (glossaire, extrait de `lookup_glossary`) :

| Segment | Sens | Place |
|---|---|---|
| `DT` | date | préfixe |
| `ID` | identifiant technique | préfixe |
| `MT` | montant | préfixe |
| `CD` | code d'une nomenclature | préfixe |
| `LIB` | libellé en clair d'un code | préfixe |
| `FLG` | drapeau 0/1 | suffixe |
| `MAJ` | dernière mise à jour de la ligne | suffixe |

`DL_…` : colonne technique de chargement, souvent une constante, sans sens métier.

Termes de table : `TIERS` = client ou partie prenante d'une opération bancaire ; `FLUX` = étape
d'une chaîne ETL, qui alimente une table cible ; `CHAINE` = enchaînement ordonné de flux.
Un terme inconnu se vérifie (`lookup_glossary`), jamais par analogie.

**Historisation** des tables P_ : une ligne par version, bornée par une date de début et une
date de fin ; la version courante porte une date de fin au `9999-12-31` [à confirmer : noms
`DT_DEB`/`DT_FIN` vus en base de test].

**Valeurs sentinelles** : `9999-12-31`, `-1`, `N/A`, `NA`, `ND`, `N.D.`, `NULL` (en texte),
`INCONNU`, `UNKNOWN`, `-`, `?`. Elles ne sont pas des NULL : les exclure ou les compter à part
dans un calcul.

## 3. Le framework ELT

Une application = une ou plusieurs **chaînes** → des **flux** → des **opérations**.

- **Chaîne** (`CHAIN_NAME`) : un enchaînement ordonné de flux.
- **Flux** (`FLOW_NAME`) : alimente une table cible, **et porte le nom de cette table**. Un même
  nom de flux peut exister dans plusieurs chaînes : préciser la chaîne.
- **Opération** (`OPERATION_NR`) : un bloc SQL ou PL/SQL, numéroté dans son flux. Environ 18 %
  des opérations sont du PL/SQL (`BEGIN … END`, `EXECUTE IMMEDIATE`). Certaines font des
  milliers de lignes.

**Ce que fait une opération** :

- un `INSERT`, un `MERGE`, un `UPDATE`, un `DELETE` ou un bloc PL/SQL ;
- ou un **`SELECT` seul**, que l'outil ETL écrit dans la table cible (`TARGET_TABLE`). Ses
  expressions vont dans les colonnes de la cible **par alias**, ou **par position** quand il
  n'y a pas d'alias : la i-ème expression dans la i-ème colonne (`ALL_TAB_COLUMNS.COLUMN_ID`).
  Un `INSERT` sans liste de colonnes est lui aussi positionnel.

**Où s'exécute une opération** : dans le schéma `*INT` de la zone de sa cible (une opération
de `DMDINT.V_M_OPERATION` s'exécute dans `DMDINT`). Un nom de table sans schéma s'y résout comme
Oracle le ferait : objet de ce schéma, sinon synonyme [à confirmer]. Dans le doute, chercher le
nom dans `ALL_OBJECTS` et `ALL_SYNONYMS` et dire quelle table est supposée.

**Gabarits `#NOM#`** : variables du framework, remplacées avant l'exécution.
`#PNDATE#` = la date de traitement, au format `YYYYMMDD` (`TO_DATE('#PNDATE#','YYYYMMDD')`).
Un gabarit peut nommer un schéma ou une table (`#DMDTRG#.#T#`), ou même `TARGET_SCHEMA`. Ne
jamais les remplacer ni les retirer d'un SQL réécrit.

**Versions** : chaque ligne de métadonnées a une `VALIDITY_END_DATE`. La version en vigueur a
une date dans le futur (`9999-12-31`) ; les anciennes versions restent, avec une date passée,
parfois sous le même flux et le même numéro. **Toujours filtrer `validity_end_date > SYSDATE`**,
sinon on lit du SQL ou des dépendances périmés.

## 4. Les métadonnées : SQMINT et les vues `V_M_*`

Chaque zone expose les métadonnées de son framework dans son `*INT`, par des vues `V_M_*`
(sur des tables `M_*` de son `*TRG` [à confirmer]) : `DMDINT`, `SDEINT`, `SDAINT`, `SIGINT`,
`SININT`…

| Vue de zone (`<ZONE>INT`) | Contenu |
|---|---|
| `V_M_OPERATION` | les opérations et leur SQL |
| `V_M_TRAC_DATA` | les dépendances déclarées entre tables |
| `V_M_FLOWDATA` | les flux et leur fréquence de chargement |
| `V_M_LOG` | l'historique d'exécution [à compléter, section 7] |

**SQMINT agrège les vues de toutes les zones** en une vue par sujet, `UNION ALL` des vues de
chaque `*INT`. C'est là qu'on interroge le framework sans savoir dans quelle zone chercher :

| Vue SQMINT | Colonnes utiles |
|---|---|
| `SQMINT.V_M_OPERATION_ALL` | `CHAIN_NAME`, `FLOW_NAME`, `OPERATION_NR`, `OPERATION_DESCRIPTION`, `TARGET_SCHEMA` (peut être un gabarit `#…#`), `TARGET_TABLE` (sans schéma), `OPERATION` (le SQL, CLOB), `VALIDITY_END_DATE` |
| `SQMINT.V_M_TRAC_DATA_ALL` | `CHAIN_NAME`, `SOURCE_APPLICATION_CODE` (zone de la source : `SDA`, `SDE`, `DMD`…), `SOURCE_NAME`, `TARGET_NAME` (le flux, donc la table cible), `VALIDITY_END_DATE` |
| `SQMINT.V_M_FLOW_DATA_ALL` | `CHAIN_NAME`, `FLOW_NAME`, `LOAD_FREQUENCY` |

D'autres colonnes existent ; les lister avant de s'en servir :

```sql
SELECT table_name, column_name, data_type
FROM all_tab_columns
WHERE owner = 'SQMINT'
ORDER BY table_name, column_id
```

Et les autres vues de métadonnées, de SQMINT et des zones :

```sql
SELECT owner, view_name
FROM all_views
WHERE owner = 'SQMINT' OR (owner LIKE '%INT' AND view_name LIKE 'V\_M\_%' ESCAPE '\')
ORDER BY owner, view_name
```

**Ce que valent ces métadonnées** :

- `V_M_OPERATION` est le SQL **réellement exécuté** : c'est la référence pour savoir comment une
  table est calculée.
- `V_M_TRAC_DATA` est **déclaré à la main**, au niveau table (pas colonne). Elle peut être
  incomplète ou périmée ; elle déclare aussi les tables STG. Pour une dépendance qui compte, la
  confirmer dans le SQL de l'opération.
- La vue `_ALL` ne dit pas toujours la zone de la cible : `TARGET_NAME` est un nom sans schéma.
  Deux tables de même nom dans deux zones peuvent s'y mélanger.

## 5. Méthodes

### Trouver un objet

Chercher par nom commun, dans les schémas de données :

```sql
SELECT owner, object_name, object_type
FROM all_objects
WHERE object_type IN ('TABLE', 'VIEW')
  AND REGEXP_LIKE(owner, '^(SDA|SDE|DMD|SIN|SIG)(STG|TRG|INT)$')
  AND object_name LIKE '%TIERS%'
ORDER BY object_name, owner
```

Puis ses colonnes (`ALL_TAB_COLUMNS`, `ORDER BY column_id`), sa clé (`ALL_CONSTRAINTS` type
`P`, sinon index uniques : les contraintes sont souvent absentes), et ce qu'est la vue derrière
un `V_X` :

```sql
SELECT text_vc FROM all_views WHERE owner = 'SDEINT' AND view_name = 'V_P_TIERS'
```

`ALL_TABLES.NUM_ROWS` est vide ou faux : compter avec `COUNT(*)`, sur un filtre si la table est
grosse.

### Qui écrit une table, et comment

```sql
SELECT chain_name, flow_name, operation_nr, operation_description, target_schema
FROM SQMINT.V_M_OPERATION_ALL
WHERE target_table = '<TABLE>' AND validity_end_date > SYSDATE
ORDER BY chain_name, flow_name, operation_nr
```

Puis lire le SQL de chaque opération (`get_operation(flux, n°)`, qui le rend en entier). Un
flux écrit souvent sa cible en plusieurs opérations, avec des tables STG intermédiaires : lire
toutes les opérations du flux, dans l'ordre.

### Qui lit une table, ou un fragment de code

```sql
SELECT chain_name, flow_name, operation_nr, target_table
FROM SQMINT.V_M_OPERATION_ALL
WHERE validity_end_date > SYSDATE
  AND UPPER(operation) LIKE '%<TABLE>%'
ORDER BY chain_name, flow_name, operation_nr
```

Chercher aussi `V_<TABLE>` et ses variantes `$C` : les autres zones lisent la vue, pas la table.

### Dépendances déclarées, de proche en proche

Un niveau :

```sql
SELECT source_application_code AS zone_source, source_name
FROM SQMINT.V_M_TRAC_DATA_ALL
WHERE target_name = '<TABLE>' AND validity_end_date > SYSDATE
```

Toute la chaîne vers l'amont, jusqu'aux sources (`extremite = 1` : rien n'alimente cette
source, en général une table SDA) :

```sql
WITH deps (zone_source, source_name, target_name) AS (
  SELECT DISTINCT source_application_code, source_name, target_name
  FROM SQMINT.V_M_TRAC_DATA_ALL
  WHERE validity_end_date > SYSDATE
),
amont (niveau, zone_source, source_name, target_name, boucle, chemin) AS (
  SELECT 1, zone_source, source_name, target_name,
         CASE WHEN source_name = target_name THEN 1 ELSE 0 END,
         CAST(target_name || ' <- ' || source_name AS VARCHAR2(4000))
  FROM deps
  WHERE target_name = '<TABLE>'
  UNION ALL
  SELECT a.niveau + 1, d.zone_source, d.source_name, d.target_name,
         CASE WHEN INSTR(' <- ' || a.chemin || ' <- ', ' <- ' || d.source_name || ' <- ') > 0
              THEN 1 ELSE 0 END,
         a.chemin || ' <- ' || d.source_name
  FROM amont a
  JOIN deps d ON d.target_name = a.source_name
  WHERE a.boucle = 0
)
SELECT niveau, zone_source, source_name, boucle, chemin,
       CASE WHEN EXISTS (SELECT 1 FROM deps d WHERE d.target_name = a.source_name)
            THEN 0 ELSE 1 END AS extremite
FROM amont a
ORDER BY chemin
```

Vers l'aval (ce qu'une table alimente) : même requête en échangeant `source_name` et
`target_name` dans le point de départ et dans la jointure. Une table atteinte par deux chemins
revient deux fois : c'est normal. Ce sont des dépendances **déclarées**, au niveau table.

### Remonter l'origine d'une colonne

1. Les opérations qui écrivent la table de la colonne, et leur SQL (ci-dessus).
2. Trouver l'expression qui produit la colonne : par alias, sinon par position
   (`ALL_TAB_COLUMNS.COLUMN_ID` de la cible face à l'ordre du `SELECT`).
3. Noter la transformation (copie, renommage, `CASE`, `NVL`, agrégat, jointure) et les filtres
   qui choisissent les lignes (`WHERE`, jointure, `#PNDATE#`).
4. La table lue est souvent une vue `*INT` : trouver la table qu'elle expose (`ALL_VIEWS`).
5. Recommencer avec cette table, jusqu'à une table qu'aucune opération n'écrit : en SDA, c'est
   la donnée brute ; ailleurs, la chaîne est coupée (PL/SQL, SQL dynamique, chargement hors
   framework) et il faut le dire.

Un nom de colonne qui se ressemble d'une étape à l'autre ne prouve rien : seul le SQL fait foi.
Un nom peut aussi mentir (une `DATE_CREATION` qui reçoit en fait la date de traitement).

### Vérifier un grain ou une clé

```sql
SELECT COUNT(*) AS nb_lignes, COUNT(DISTINCT <col1> || '|' || <col2>) AS nb_cles
FROM <SCHEMA>.<TABLE>
```

Égalité = clé possible **dans les données actuelles**, pas garantie. Sur une table historisée,
la clé inclut la date de début de version, ou se vérifie sur la version courante seulement.

## 6. Pièges

- Lire une table TRG d'une autre zone au lieu de sa vue INT : ce n'est pas ce que lit l'ELT.
- Oublier `validity_end_date > SYSDATE` : opérations et dépendances périmées.
- Prendre une table STG pour une source : elle est écrasée à chaque run, c'est une étape.
- Croire `V_M_TRAC_DATA` complète : elle est saisie à la main.
- Croire un commentaire, un nom de colonne ou une description d'opération sans lire le SQL.
- Compter les sentinelles (`-1`, `9999-12-31`, `N/A`) comme des valeurs réelles.
- Lire toutes les versions d'une table P_ historisée quand on veut l'état courant.
- Choisir un schéma au hasard quand un nom existe dans plusieurs.
- `search_objects`, `describe_table` et les schémas zone + type ne couvrent pas SQMINT :
  l'interroger directement.

## 7. Exécution et logs [à compléter]

Ce qui est connu :

- Chaque zone expose son historique d'exécution dans `<ZONE>INT.V_M_LOG` [à confirmer en prod :
  en base de test, colonnes `ID_OPERATION`, `DT_DEBUT`, `DT_FIN`, `STATUT` (`OK`, `ERREUR`),
  `NB_LIGNES`, `MESSAGE_ERREUR`, sur la table `<ZONE>TRG.OPERATION_LOG_HEADER`].
- La fréquence de chargement d'un flux est dans `V_M_FLOW_DATA_ALL.LOAD_FREQUENCY`.

À compléter :

- tables et vues de logs (en-tête, détail, rejets…) et leur vue agrégée dans SQMINT, s'il y en a ;
- comment relier une ligne de log à son opération (chaîne, flux, numéro) ;
- valeurs de statut et leur sens ;
- ordonnancement : qui lance les chaînes, à quelle heure, dans quel ordre ;
- savoir si une table est à jour : date du dernier chargement réussi ;
- reprise après échec, rejeu d'une date (`#PNDATE#`).

## 8. Répondre

- Dire d'où vient chaque fait : quelle vue, quelle opération (`chaîne.flux op n°`), quelle
  requête.
- Séparer ce qui est observé (requête exécutée) de ce qui est supposé, et donner la requête qui
  trancherait.
- Si une source manque (PL/SQL non lisible, table invisible pour le compte, logs inconnus), le
  dire et nommer ce qui manque.
