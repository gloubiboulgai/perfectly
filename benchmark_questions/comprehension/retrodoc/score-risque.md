Comment est calculé SCORE_RISQUE dans W_CLIENT_360 ?

## Référence

- Il est calculé dans l'opération 4 de DMD_LOAD (flux W_CLIENT_360), à partir des opérations du
  client jusqu'à la date de traitement #PNDATE#.
- Chaque montant est signé selon le type : VIREMENT positif ; PAIEMENT_CB, PRELEVEMENT et
  RETRAIT négatifs. MONTANT_TOTAL est leur somme par client.
- HAUT si MONTANT_TOTAL est négatif et que le client a plus de 5 opérations ; MOYEN s'il est
  négatif avec 5 opérations ou moins ; BAS sinon.
- INCONNU pour un client sans aucune opération.

## Notes

Teste : la rétro-doc d'une colonne calculée, dont la règle n'existe que dans le SQL.
Piège : la branche NB_OPERATIONS = 0 du CASE ne sert jamais ; INCONNU vient du NVL final.
Complément : un type inconnu compte comme positif (ELSE MONTANT).
Outils attendus : trace_column, get_operation.
DWH réel : un indicateur calculé par un CASE dans un datamart.
