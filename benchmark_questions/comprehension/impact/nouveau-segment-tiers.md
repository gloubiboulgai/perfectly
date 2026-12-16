La source va créer un nouveau SEGMENT, 'BANQUE_PRIVEE', dans SDATRG.TIERS. Faut-il adapter des
chargements ? Qu'est-ce qui change dans les datamarts ?

## Référence

- Aucun chargement n'est à adapter : SEGMENT est recopié tel quel, sans CASE, sans filtre ni
  jointure sur sa valeur. SDETRG.P_TIERS (opération 1 de SDE_LOAD), puis DMDTRG.D_TIERS
  (opération 1 de DMD_LOAD), DMDTRG.F_OPERATION (opération 2, par la jointure sur ID_TIERS),
  DMDSTG.STG_OPERATION (opération 3) et DMDTRG.W_CLIENT_360 (opération 4).
- Ce qui change : une nouvelle catégorie apparaît dans toutes les analyses par segment.
- Pas touchés : les indicateurs de W_CLIENT_360 (NB_OPERATIONS, montants, STATUT,
  CANAL_PREFERE, SCORE_RISQUE) ne lisent pas SEGMENT.
- Ce que le DWH ne voit pas : les rapports et requêtes hors framework qui listent les segments
  connus, à vérifier avec leurs utilisateurs. Le commentaire de SDAINT.V_TIERS.SEGMENT
  (« PARTICULIER, PRO, PREMIUM ») est à mettre à jour.

## Notes

Teste : une nouvelle valeur sans effet sur les calculs : ne pas inventer d'impact, mais dire ce
qui n'est pas visible.
Piège : affirmer un impact sur SCORE_RISQUE ou STATUT, ou conclure « aucun impact » sans parler
des rapports hors DWH.
Outils attendus : find_impacts, get_operation pour vérifier l'absence de CASE ou de filtre,
list_distinct_values pour les segments actuels.
DWH réel : une colonne de code recopiée sans transformation jusqu'aux datamarts.
