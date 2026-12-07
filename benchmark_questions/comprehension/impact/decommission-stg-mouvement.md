Est-ce que SDASTG.STG_MOUVEMENT sert encore ? On peut la supprimer ?

## Référence

- Rien dans le framework ne s'en sert : aucune opération ne la lit ni ne l'alimente, aucune vue ne
  la lit, et elle n'apparaît pas dans V_M_TRAC_DATA.
- C'est une candidate à la suppression, à confirmer : les lectures hors framework (requêtes
  d'analystes, exports, autres outils) ne sont pas visibles depuis le DWH.

## Notes

Teste : le décommissionnement : prouver une absence, et dire ce qu'on ne voit pas.
Piège : conclure « supprimable » sans réserve.
Outils attendus : search_sql, get_dependencies dans les deux sens, find_impacts.
DWH réel : une table de staging ou de travail dont on doute.
