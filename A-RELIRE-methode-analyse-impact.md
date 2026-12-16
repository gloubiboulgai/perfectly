# À relire : méthode d'analyse d'impact pour l'agent

Brouillon du 2026-12-16. La méthode est écrite pour être donnée telle quelle à l'agent (section 1).
Où la placer et ce qu'elle demande au code : section 2. Rien n'est implémenté.

## 1. La méthode

> Un problème touche une ou plusieurs colonnes sources. Tu dois dire quelles colonnes et quels
> datamarts en aval sont vraiment touchés, avec quelle certitude, et ce que tu ne peux pas voir.
> Le graphe dit « vient de » ; c'est toi qui juges si le problème passe chaque étape.

### Étape 0 : qualifier le problème

- **Quelles colonnes exactement** : `SCHEMA.TABLE.COLONNE`. Si besoin : `search_objects`,
  `describe_table`.
- **Quelle nature** : le jugement en dépend.

| Nature | Exemple |
| --- | --- |
| Structure | colonne supprimée, renommée, type ou longueur changés |
| Nouvelle valeur | un code `TYPE_MVT = 'XX'` jamais vu |
| Nulls | la colonne arrive vide sur une partie des lignes |
| Doublons | la clé n'est plus unique en source |
| Valeur fausse | montants faux, mauvaise date |
| Retard ou échec | la table n'est pas chargée ce jour |

- **Combien de lignes** : `run_select` (compte des lignes concernées). Zéro ligne : pas
  d'impact sur les données, il reste la structure.

### Étape 1 : lister tout ce qui est en aval

- `find_impacts` sur chaque colonne source.
- Un résumé par chaîne n'est pas une réponse : zoomer sur chaque chaîne (`zoom="CHAINE"`), puis
  sur un flux si besoin.
- Retard ou échec : niveau table, `get_dependencies(table, direction="down")`. Tout ce qui est en
  aval est en retard ; passer directement à l'étape 4.
- Plusieurs sources : une ligne par colonne finale, avec toutes les sources qui l'atteignent.

### Étape 2 : trier chaque étape selon sa nature et celle du problème

Chaque lien a une nature : valeur (`->`), filtre ou jointure (« Lignes touchées »), table (`T.*`).
Le tableau dit ce qu'il faut regarder dans le SQL de l'étape (`get_operation(flux, op)`).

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
- **à vérifier** : dépend des données (étape 3) ;
- **écarté** : l'étape absorbe le problème (filtre qui exclut la valeur, `DISTINCT`, `NVL`
  voulu). Tout ce qui n'est atteint que par cette étape est écarté aussi ; ce qui est atteint
  par un autre chemin reste à juger.

Ordre : niveau 1 d'abord, puis les étapes qui changent la forme (agrégation, jointure, filtre).
Une copie directe ne demande pas de lire le SQL.

### Étape 3 : vérifier sur les données, seulement ce qui est à vérifier

- **Filtre** : `list_distinct_values` sur la colonne filtrée. La valeur en cause est-elle dans
  la liste que le `WHERE` garde ?
- **Jointure** : `check_grain` sur la clé côté référentiel. Unique : pas de multiplication.
  Pas unique : les lignes sont multipliées.
- **Correspondance** : `run_select` qui compte les lignes sources sans correspondant dans la
  table jointe.

### Étape 4 : rapporter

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

### Garde-fous

- Ne pas conclure « aucun impact » sans dire ce que le graphe ne voit pas.
- Ne pas mettre « certain » sans avoir lu le SQL de l'étape, ou avoir vérifié sur les données.
- Ne pas ouvrir toutes les opérations : un verdict « probable non vérifié » vaut mieux qu'un
  rapport inachevé.

## 2. Points ouverts

- **Où placer la méthode** :
  - `instructions` du serveur FastMCP : vue par tous les clients, mais toujours dans le contexte ;
  - `@mcp.prompt("analyse_impact")` : portable, mais l'utilisateur doit la choisir ;
  - un outil `get_method("impact")` que la docstring de `find_impacts` cite : chargé à la
    demande, mais l'agent peut l'ignorer.
- **Ce que la méthode demande au code** :
  - `find_impacts` sur plusieurs colonnes en un appel, colonnes finales dédoublonnées ;
  - le zoom en boucle sur chaque chaîne coûte des appels : une sortie plus compacte par chaîne
    (colonnes finales seulement) suffirait à l'étape 1 ;
  - savoir si une étape est une copie, une agrégation ou un `CASE` éviterait des
    `get_operation` : le parseur pourrait l'écrire dans `edges.csv` (colonne `calcul`).
- **Évals** : un cas par ligne du tableau de l'étape 2, avec une référence qui dit ce qui est
  touché et ce qui est écarté. À ajouter dans `benchmark_questions/*/impact`.
