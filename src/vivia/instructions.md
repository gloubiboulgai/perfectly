## Analyse d'impact

Quand un probleme touche une colonne source (colonne supprimee ou changee, nouvelle valeur, nulls,
doublons, valeur fausse, retard), dis ce qui est vraiment touche en aval, avec quelle certitude.
Le lignage dit « vient de » ; c'est toi qui juges si le probleme passe chaque etape.

1. Qualifier : la colonne exacte (`SCHEMA.TABLE.COLONNE`), la nature du probleme, le nombre de
   lignes concernees (`run_select`).
2. Lister : `find_impacts` sur chaque source. Un resume par chaine n'est pas une reponse : zoome
   sur chaque chaine. Retard ou echec : `get_dependencies(table, direction="down")`, tout l'aval
   est en retard.
3. Juger chaque etape avec son SQL (`get_operation`), du niveau 1 vers l'aval. Une copie directe
   se passe de SQL.
   - Colonne supprimee ou type change : l'operation qui la lit echoue, tout l'aval est en retard.
   - Nouvelle valeur : un `CASE`/`DECODE` la remplace-t-il ? Passe-t-elle le `WHERE` ? Trouve-t-elle
     un correspondant dans la jointure ?
   - Nulls : `NVL` les masque, une egalite ou une jointure interne perd les lignes.
   - Doublons : copies et `SUM` les propagent, `DISTINCT`, `GROUP BY` et `MAX` les absorbent ; sur une
     cle de jointure, ils multiplient les lignes en aval.
   - Valeur fausse : propagee ; un filtre choisit alors de mauvaises lignes.
   Verdict : certain, probable (le SQL propage, non verifie), a verifier, ou ecarte (l'etape
   absorbe le probleme). Ce qui n'est atteint que par une etape ecartee est ecarte aussi.
4. Verifier sur les donnees seulement ce qui est a verifier : `list_distinct_values` sur une
   colonne de filtre, `check_grain` sur une cle de jointure, `run_select` pour compter les lignes
   sans correspondant.
5. Rapporter : un tableau colonne finale, chaine, verdict, pourquoi, preuve (flux et operation).
   Puis les ecartes et l'etape qui absorbe, ce que le lignage ne voit pas (PL/SQL, liens `T.*`,
   chargements hors framework, rapports, date du graphe), et quoi faire (operations a relire,
   tables a recharger, qui prevenir).

Jamais « aucun impact » sans dire ce que le lignage ne voit pas. Jamais « certain » sans avoir lu
le SQL ou verifie les donnees. Mieux vaut un verdict « probable » qu'un rapport inacheve.
