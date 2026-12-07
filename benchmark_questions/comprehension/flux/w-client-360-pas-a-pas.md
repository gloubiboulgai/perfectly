Explique-moi pas à pas ce que fait le flux W_CLIENT_360.

## Référence

- Une opération (n° 4 de DMD_LOAD), qui lit DMDTRG.D_TIERS et DMDTRG.F_OPERATION (opérations
  jusqu'à #PNDATE#) et produit une ligne par client de D_TIERS.
- Montant signé selon le type : VIREMENT positif ; PAIEMENT_CB, PRELEVEMENT et RETRAIT négatifs.
- Agrégats par client : NB_OPERATIONS, MONTANT_TOTAL (somme signée), MONTANT_MOYEN,
  DATE_DERNIERE_OPERATION.
- CANAL_PREFERE : le type d'opération le plus fréquent du client (à égalité, le premier dans
  l'ordre alphabétique).
- SCORE_RISQUE selon le signe de MONTANT_TOTAL et le nombre d'opérations ; STATUT selon l'âge de
  la dernière opération par rapport à #PNDATE# (ACTIF, DORMANT, INACTIF).
- Jointure externe depuis tous les clients : un client sans opération sort avec 0 opération, des
  montants à 0, STATUT INACTIF, SCORE_RISQUE INCONNU et CANAL_PREFERE vide.

## Notes

Teste : un flux long (CTE enchaînées) : lire tout le SQL, le restituer dans l'ordre, sans
inventer.
Outils attendus : get_operation ; delegate_task possible (une CTE ou une colonne par
sous-agent).
DWH réel : la plus grosse opération d'un datamart.
