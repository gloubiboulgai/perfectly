Les mouvements d'hier de SDATRG.MOUVEMENT sont arrivés avec des montants multipliés par 100,
et ont été chargés cette nuit. Quelles colonnes des datamarts sont fausses, et lesquelles ne
le sont pas ?

## Référence

- Faux par copie : SDETRG.P_FLUX.MONTANT (flux P_FLUX, opération 2 de SDE_LOAD),
  SDESTG.STG_FLUX.MONTANT (opération 3), DMDTRG.F_OPERATION.MONTANT (opération 2 de DMD_LOAD),
  DMDSTG.STG_OPERATION.MONTANT (opération 3). Hier est bien chargé : les opérations gardent
  les dates jusqu'à J-1.
- Faux par calcul, dans DMDTRG.W_CLIENT_360 (opération 4) : MONTANT_TOTAL et MONTANT_MOYEN,
  somme et moyenne du montant signé, pour les clients qui ont un mouvement hier.
- À vérifier : SCORE_RISQUE dépend du signe de MONTANT_TOTAL. Il ne change que pour les clients
  dont le total change de signe ; une requête sur les clients concernés le dit.
- Pas touchés : NB_OPERATIONS, DATE_DERNIERE_OPERATION, STATUT et CANAL_PREFERE ne lisent pas
  le montant ; les colonnes de D_TIERS non plus.
- À faire : corriger les mouvements d'hier en source, puis relancer P_FLUX et STG_FLUX
  (SDE_LOAD), puis F_OPERATION, STG_OPERATION et W_CLIENT_360 (DMD_LOAD).

## Notes

Teste : une valeur fausse suivie colonne par colonne, à travers une agrégation et un CASE.
Piège : déclarer toute la ligne de W_CLIENT_360 fausse, ou affirmer que SCORE_RISQUE change
sans le vérifier.
Outils attendus : find_impacts sur SDATRG.MOUVEMENT.MONTANT, get_operation pour l'opération 4 de
DMD_LOAD, run_select pour compter les mouvements et les clients d'hier.
DWH réel : une colonne de montant agrégée dans une table wide ou un fait agrégé.
