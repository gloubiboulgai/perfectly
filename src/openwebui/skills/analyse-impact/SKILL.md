---
name: analyse-impact
description: Dire ce qu'un problème ou un changement sur une colonne ou une table source touche vraiment en aval (colonne supprimée ou changée, nouvelle valeur, nulls, doublons, valeur fausse, flux en retard), avec quelle certitude et qui prévenir ; ou, après une source cassée sur des dates, quelles chaînes vérifier, recharger ou dépiler. À charger avant toute analyse d'impact.
---

# Analyse d'impact

Le lignage (`find_impacts`) dit « vient de ». C'est toi qui juges si le problème passe chaque
étape. Le but : un verdict par colonne finale, avec sa preuve, et ce que le lignage ne voit pas.

**Une source cassée sur des dates** (quelles chaînes vérifier, recharger, dépiler) : lis
`references/chaines.md` et suis-le. Les étapes 3 et 4 ci-dessous y servent à prouver qu'une
chaîne n'est pas touchée.

## 1. Qualifier le problème

- **La colonne exacte** : `SCHEMA.TABLE.COLONNE` (`search_objects`, `describe_table` si besoin).
- **Sa nature**, dont dépend tout le jugement :

| Nature | Exemple |
| --- | --- |
| Structure | colonne supprimée, renommée, type ou longueur changés |
| Nouvelle valeur | un code `TYPE_MVT = 'XX'` jamais vu |
| Nulls | la colonne arrive vide sur une partie des lignes |
| Doublons | la clé n'est plus unique en source |
| Valeur fausse | montants faux, mauvaise date |
| Retard ou échec | la table n'est pas chargée ce jour |

- **Combien de lignes** : `run_select` (un `COUNT`). Zéro ligne : pas d'impact sur les données,
  il reste la structure.

## 2. Lister tout ce qui est en aval

- `find_impacts` sur chaque colonne source. Toute une table touchée :
  `find_impacts("SCHEMA.TABLE.*")`, toutes ses colonnes en un appel.
- Un résumé par chaîne n'est pas une réponse : zoome sur chaque chaîne (`zoom="CHAINE"`), puis
  sur un flux si besoin. Plusieurs chaînes : une par sous-agent (`delegate_task`), avec dans
  `context` la colonne source, la nature du problème et la chaîne ; dis-lui de charger ce skill
  et de rendre les étapes 3 à 5 pour sa chaîne.
- Retard ou échec : niveau table, `get_dependencies(table, direction="down")`, avec `zoom` sur
  chaque chaîne si le résultat est résumé. Tout l'aval est en retard : passe à l'étape 5.
- Plusieurs sources : une ligne par colonne finale, avec toutes les sources qui l'atteignent.

## 3. Juger chaque étape

Chaque lien a une nature : valeur (`->`), filtre ou jointure (« Lignes touchées »), table (`T.*`).
Le SQL de l'étape : `get_operation(flux, op)`. Commence au niveau 1, puis les étapes qui changent
la forme (agrégation, jointure, filtre). Une copie directe se passe de SQL.

| Problème | Lien valeur | Lien filtre | Lien jointure |
| --- | --- | --- | --- |
| Structure | l'opération échoue : certain au niveau 1, tout l'aval en retard | idem | idem |
| Nouvelle valeur | `CASE`/`DECODE` : valeur par défaut, `NULL` ou erreur ? | la valeur passe-t-elle le `WHERE` ? | trouve-t-elle un correspondant ? Sinon ligne perdue (jointure interne) ou attributs vides (externe) |
| Nulls | `NVL`/`COALESCE` masque ; `SUM`/`AVG` ignorent ; `COUNT(col)` baisse | `col = x` écarte les nulls | jointure interne : lignes perdues |
| Doublons | copiés ; `SUM` gonfle ; `DISTINCT`/`GROUP BY`/`MAX` absorbent | peu d'effet | clé de jointure : lignes multipliées en aval |
| Valeur fausse | propagée ; agrégée, elle fausse le total | mauvaises lignes choisies | mauvais rattachement |

Verdict par étape :

- **certain** : le SQL ne laisse pas de doute (colonne supprimée, copie directe) ;
- **probable** : le SQL propage, non vérifié sur les données ;
- **à vérifier** : dépend des données (étape 4) ;
- **écarté** : l'étape absorbe le problème (filtre qui exclut la valeur, `DISTINCT`, `NVL`
  voulu). Ce qui n'est atteint que par cette étape est écarté aussi ; ce qui est atteint par un
  autre chemin reste à juger.

## 4. Vérifier sur les données, seulement ce qui est à vérifier

- **Filtre** : `list_distinct_values` sur la colonne filtrée. La valeur en cause est-elle dans
  ce que le `WHERE` garde ?
- **Jointure** : `check_grain` sur la clé côté référentiel. Unique : pas de multiplication.
- **Correspondance** : `run_select` qui compte les lignes sources sans correspondant.

## 5. Rapporter

Un tableau, une ligne par colonne finale ou datamart :

| Colonne finale | Chaîne | Verdict | Pourquoi | Preuve |
| --- | --- | --- | --- | --- |
| `DMDTRG.F_X.MT` | `CHAINE` | probable | `SUM` sur la source | flux `P_X` op 3 |

Puis :

- **Les écartés**, avec l'étape qui absorbe : c'est souvent ce qui rassure le plus.
- **Ce qui n'est pas vu** : opérations PL/SQL, liens `T.*` (colonnes inconnues), chargements
  hors framework, rapports Tableau, requêtes d'analystes, date du graphe.
- **Quoi faire** : opérations à relire, tables à recharger, qui prévenir (propriétaires des
  datamarts touchés).

## Garde-fous

- Jamais « aucun impact » sans dire ce que le lignage ne voit pas.
- Jamais « certain » sans avoir lu le SQL de l'étape ou vérifié sur les données.
- Ne pas ouvrir toutes les opérations : un verdict « probable » vaut mieux qu'un rapport inachevé.
