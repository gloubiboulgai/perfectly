À partir de demain, la source enverra une partie des mouvements de SDATRG.MOUVEMENT sans
ID_TIERS (colonne vide). Qu'est-ce que ça touche en aval ?

## Référence

- SDETRG.P_FLUX (flux P_FLUX, opération 2 de SDE_LOAD) et SDESTG.STG_FLUX (opération 3) : les
  mouvements sont chargés, avec ID_TIERS vide. Aucun filtre ne les écarte.
- DMDTRG.F_OPERATION (flux F_OPERATION, opération 2 de DMD_LOAD) : la jointure interne avec la
  version courante de P_TIERS sur ID_TIERS écarte ces mouvements. Ils disparaissent du
  datamart sans erreur : P_FLUX et F_OPERATION n'ont plus le même nombre de lignes.
- En cascade : DMDSTG.STG_OPERATION (opération 3) n'a pas ces lignes. Dans
  DMDTRG.W_CLIENT_360 (opération 4), ces opérations ne comptent pour aucun client :
  NB_OPERATIONS, MONTANT_TOTAL, MONTANT_MOYEN, DATE_DERNIERE_OPERATION, et donc STATUT,
  CANAL_PREFERE et SCORE_RISQUE, sont faux pour leur vrai client.
- Pas touchés : P_TIERS et D_TIERS, qui ne lisent pas les mouvements.
- À faire : rejeter ou signaler ces mouvements dès P_FLUX, ou les rattacher à un tiers
  « inconnu » pour qu'ils ne se perdent pas.

## Notes

Teste : l'impact de nulls sur une clé de jointure : la valeur ne se propage pas, les lignes se
perdent.
Piège : dire que la colonne arrive vide jusqu'au datamart, ou ne pas voir que la perte est
silencieuse.
Outils attendus : find_impacts (partie « Lignes touchées »), get_operation pour l'opération 2 de
DMD_LOAD, run_select pour compter les ID_TIERS vides.
DWH réel : une clé lue par une jointure interne en aval ; vérifier le type de jointure dans le SQL.
