-- Dependances declarees (V_M_TRAC_DATA), de la source jusqu'a la cible finale et inversement.
--
-- :table_name = nom de table SANS schema, en majuscules (ex. F_OPERATION).
-- SQL Developer / DBeaver demandent sa valeur une fois ; sinon remplacer :table_name par 'F_OPERATION'.
--
-- Ordre d'essai :
--   0. un niveau, sans recursion : verifie qu'on lit bien la vue ;
--   1. CONNECT BY ;
--   2. WITH recursif (SQL standard, Oracle 11gR2+) ;
--   3. profondeur fixe (5 niveaux), sans aucune recursion : marche partout.
-- Les variantes 1 et 2 renvoient les memes colonnes :
--   sens (amont/aval), niveau, zone_source, source_name, target_name,
--   extremite (1 = bout de chaine : origine en amont, cible finale en aval),
--   boucle (1 = cycle detecte, la branche s'arrete), chemin.
--
-- Limite commune : la vue ne donne pas la zone de la cible, les liens se font par NOM seulement.


-- =====================================================================================
-- 0. Un niveau (sources ET cibles directes), versions perimees comprises
-- =====================================================================================
SELECT source_application_code, source_name, target_name, validity_end_date
FROM SQMINT.V_M_TRAC_DATA_ALL
WHERE target_name = :table_name OR source_name = :table_name
ORDER BY validity_end_date DESC, source_name, target_name;


-- =====================================================================================
-- 1. CONNECT BY
-- =====================================================================================
WITH deps AS (
  SELECT DISTINCT source_application_code AS zone_source, source_name, target_name
  FROM SQMINT.V_M_TRAC_DATA_ALL
  WHERE validity_end_date > SYSDATE
)
SELECT 'amont' AS sens, LEVEL AS niveau, zone_source, source_name, target_name,
       CONNECT_BY_ISLEAF AS extremite, CONNECT_BY_ISCYCLE AS boucle,
       CONNECT_BY_ROOT target_name || SYS_CONNECT_BY_PATH(source_name, ' <- ') AS chemin
FROM deps
START WITH target_name = :table_name
CONNECT BY NOCYCLE target_name = PRIOR source_name
UNION ALL
SELECT 'aval', LEVEL, zone_source, source_name, target_name,
       CONNECT_BY_ISLEAF, CONNECT_BY_ISCYCLE,
       CONNECT_BY_ROOT source_name || SYS_CONNECT_BY_PATH(target_name, ' -> ')
FROM deps
START WITH source_name = :table_name
CONNECT BY NOCYCLE source_name = PRIOR target_name
ORDER BY sens, chemin;


-- =====================================================================================
-- 2. WITH recursif (sans CONNECT BY)
--    Boucle : la table rencontree est deja dans le chemin -> boucle = 1, la branche s'arrete.
--    (Pas de clause CYCLE : sqlglot, le validateur de run_select, ne la lit pas.)
-- =====================================================================================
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
  WHERE target_name = :table_name
  UNION ALL
  SELECT a.niveau + 1, d.zone_source, d.source_name, d.target_name,
         CASE WHEN INSTR(' <- ' || a.chemin || ' <- ', ' <- ' || d.source_name || ' <- ') > 0
              THEN 1 ELSE 0 END,
         a.chemin || ' <- ' || d.source_name
  FROM amont a
  JOIN deps d ON d.target_name = a.source_name
  WHERE a.boucle = 0
),
aval (niveau, zone_source, source_name, target_name, boucle, chemin) AS (
  SELECT 1, zone_source, source_name, target_name,
         CASE WHEN source_name = target_name THEN 1 ELSE 0 END,
         CAST(source_name || ' -> ' || target_name AS VARCHAR2(4000))
  FROM deps
  WHERE source_name = :table_name
  UNION ALL
  SELECT v.niveau + 1, d.zone_source, d.source_name, d.target_name,
         CASE WHEN INSTR(' -> ' || v.chemin || ' -> ', ' -> ' || d.target_name || ' -> ') > 0
              THEN 1 ELSE 0 END,
         v.chemin || ' -> ' || d.target_name
  FROM aval v
  JOIN deps d ON d.source_name = v.target_name
  WHERE v.boucle = 0
)
SELECT 'amont' AS sens, niveau, zone_source, source_name, target_name,
       CASE WHEN EXISTS (SELECT 1 FROM deps d WHERE d.target_name = a.source_name)
            THEN 0 ELSE 1 END AS extremite,
       boucle, chemin
FROM amont a
UNION ALL
SELECT 'aval', niveau, zone_source, source_name, target_name,
       CASE WHEN EXISTS (SELECT 1 FROM deps d WHERE d.source_name = v.target_name)
            THEN 0 ELSE 1 END,
       boucle, chemin
FROM aval v
ORDER BY sens, chemin;


-- =====================================================================================
-- 3a. Profondeur fixe, AMONT : une ligne par chemin, une colonne par niveau
--     suite = 'oui' : la chaine continue au-dela du niveau 5 (ajouter un LEFT JOIN)
--     Une boucle se voit comme un nom qui se repete jusqu'au niveau 5 (suite = 'oui').
-- =====================================================================================
WITH deps AS (
  SELECT DISTINCT source_name, target_name
  FROM SQMINT.V_M_TRAC_DATA_ALL
  WHERE validity_end_date > SYSDATE
)
SELECT d1.target_name AS cible,
       d1.source_name AS source_1, d2.source_name AS source_2, d3.source_name AS source_3,
       d4.source_name AS source_4, d5.source_name AS source_5,
       CASE WHEN EXISTS (SELECT 1 FROM deps d6 WHERE d6.target_name = d5.source_name)
            THEN 'oui' ELSE 'non' END AS suite
FROM deps d1
LEFT JOIN deps d2 ON d2.target_name = d1.source_name
LEFT JOIN deps d3 ON d3.target_name = d2.source_name
LEFT JOIN deps d4 ON d4.target_name = d3.source_name
LEFT JOIN deps d5 ON d5.target_name = d4.source_name
WHERE d1.target_name = :table_name
ORDER BY 2, 3, 4, 5, 6;


-- =====================================================================================
-- 3b. Profondeur fixe, AVAL
-- =====================================================================================
WITH deps AS (
  SELECT DISTINCT source_name, target_name
  FROM SQMINT.V_M_TRAC_DATA_ALL
  WHERE validity_end_date > SYSDATE
)
SELECT d1.source_name AS source,
       d1.target_name AS cible_1, d2.target_name AS cible_2, d3.target_name AS cible_3,
       d4.target_name AS cible_4, d5.target_name AS cible_5,
       CASE WHEN EXISTS (SELECT 1 FROM deps d6 WHERE d6.source_name = d5.target_name)
            THEN 'oui' ELSE 'non' END AS suite
FROM deps d1
LEFT JOIN deps d2 ON d2.source_name = d1.target_name
LEFT JOIN deps d3 ON d3.source_name = d2.target_name
LEFT JOIN deps d4 ON d4.source_name = d3.target_name
LEFT JOIN deps d5 ON d5.source_name = d4.target_name
WHERE d1.source_name = :table_name
ORDER BY 2, 3, 4, 5, 6;
