# Source cassée : quelles chaînes vérifier, recharger, dépiler

La question donne une source cassée (un fichier reçu) et des dates logiques. Elle demande, pour
chaque chaîne :

- **vérifier** : la chaîne consomme la source, directement ou en cascade ;
- **recharger** : elle a déjà chargé une date touchée, ses données sont à refaire ;
- **dépiler** : avant de la recharger, retirer ce qu'elle a chargé, sinon le rechargement
  l'ajoute une seconde fois (chargement incrémental).

Chaque liste contient la suivante : une chaîne à dépiler est à recharger, une chaîne à
recharger est à vérifier. Le but : n'oublier aucune chaîne. Dans le doute, la décision la plus
forte.

Les dates logiques sont celles de la question, jamais supposées. Sans date, demande-la : sans
elle, on ne sait pas quels chargements sont touchés.

## 1. Les flux qui lisent la source

```sql
SELECT ll_chaine, ll_flow, cd_appli_chaine, ll_source_file
FROM sqmint.v_expl_flow_sources$c
WHERE UPPER(ll_source_file) LIKE '%CPT_SOLDE%'   -- la source de la question
ORDER BY ll_chaine, ll_flow
```

Garde les fichiers qui sont la source de la question : un nom proche n'est pas forcément le
même fichier. Rien trouvé : élargis le motif, puis dis-le.

## 2. Les chaînes touchées, leurs chargements, leur mode

Une requête, à copier en remplaçant les fichiers retenus et la première date logique touchée :

```sql
WITH directs AS (          -- les flux qui lisent les fichiers retenus a l'etape 1
  SELECT DISTINCT ll_chaine AS chain_name, ll_flow AS flow_name
  FROM sqmint.v_expl_flow_sources$c
  WHERE ll_source_file IN ('CPT_SOLDE.csv')
),
ecrites AS (               -- les tables qu'ils ecrivent ; le flux porte en general leur nom
  SELECT flow_name AS table_name FROM directs
  UNION
  SELECT o.target_table FROM sqmint.v_m_operation_all o
  JOIN directs d ON d.chain_name = o.chain_name AND d.flow_name = o.flow_name
  WHERE o.validity_end_date > SYSDATE
),
touches AS (               -- niveau 0 : les directs ; puis tout l'aval declare
  SELECT chain_name, flow_name, 0 AS niveau FROM directs
  UNION ALL
  SELECT chain_name, target_name, LEVEL
  FROM sqmint.v_m_trac_data_all
  START WITH source_name IN (SELECT table_name FROM ecrites)
  CONNECT BY NOCYCLE PRIOR target_name = source_name
),
chargements AS (           -- depuis la premiere date logique touchee, et apres
  SELECT chain_name, COUNT(*) AS nb, MAX(logical_load_date) AS derniere,
         LISTAGG(DISTINCT load_status, ', ') WITHIN GROUP (ORDER BY load_status) AS statuts
  FROM sqmint.v_load_log_header_all
  WHERE logical_load_date >= DATE '2026-11-03'
  GROUP BY chain_name
),
incrementales AS (         -- un flux touche a une operation incrementale
  SELECT DISTINCT o.chain_name
  FROM sqmint.v_m_operation_all o
  JOIN touches t ON t.chain_name = o.chain_name AND t.flow_name = o.flow_name
  WHERE o.validity_end_date > SYSDATE AND o.register_02 = 'IN'
)
SELECT t.chain_name AS chaine, MIN(t.niveau) AS niveau,
       LISTAGG(DISTINCT t.flow_name, ', ') WITHIN GROUP (ORDER BY t.flow_name) AS flux_touches,
       NVL(MAX(c.nb), 0) AS chargements, MAX(c.derniere) AS derniere_date,
       MAX(c.statuts) AS statuts,
       MAX(CASE WHEN i.chain_name IS NOT NULL THEN 'IN' END) AS incremental
FROM touches t
LEFT JOIN chargements c ON c.chain_name = t.chain_name
LEFT JOIN incrementales i ON i.chain_name = t.chain_name
GROUP BY t.chain_name
ORDER BY niveau, chaine
```

- `niveau` : 0, la chaîne lit la source ; 1, elle lit une table écrite au niveau 0 ; etc.
- `chargements` : les chargements de la chaîne depuis la première date touchée, dates
  suivantes comprises : un chargement plus tardif relit souvent l'historique (cumul, agrégat).
- `incremental` : `IN` si un flux touché a une opération incrémentale (`REGISTER_02 = 'IN'`).

`V_M_TRAC_DATA_ALL` est déclaré à la main. Complète avec `get_code_dependencies(table, "down")`
sur les tables écrites au niveau 0 : une chaîne qu'il trouve en plus est à vérifier aussi.

## 3. Décider, chaîne par chaîne

| La chaîne... | Décision par défaut |
| --- | --- |
| est dans le résultat de l'étape 2 | vérifier |
| a `chargements` > 0 | recharger |
| a `chargements` > 0 et `incremental` = `IN` | dépiler |

Tu ne retires une décision par défaut qu'avec une preuve, citée dans la réponse :

- **recharger** : le problème ne traverse pas les opérations de la chaîne (étapes 3 et 4 du
  skill : la colonne cassée n'est pas lue, un filtre l'écarte) ;
- **dépiler** : l'opération remplace elle-même la tranche de la date (`REGISTER_01 =
  'REPLACEINC'`, instruction `DELETE_FROM` ou `DROP_PARTITION`).

Sans preuve, la décision par défaut reste.

## 4. Rendre

Un tableau, une ligne par chaîne : chaîne, niveau, décision, pourquoi. Puis le bloc `chaines` :
chaque ligne liste toutes les chaînes de sa décision, `aucune` si elle est vide.

```chaines
vérifier : CH_A, CH_B, CH_C
recharger : CH_A, CH_B
dépiler : CH_A
```
