Un client a STATUT = 'DORMANT' dans W_CLIENT_360 : qu'est-ce que ça veut dire exactement ?

## Référence

- STATUT est calculé dans l'opération 4 de DMD_LOAD (flux W_CLIENT_360), à partir de la date de
  la dernière opération du client, comparée à la date de traitement #PNDATE#, pas à la date du
  jour.
- DORMANT : la dernière opération date de 8 à 30 jours avant #PNDATE#.
- Les autres valeurs : ACTIF si elle date de 7 jours ou moins, INACTIF au-delà de 30 jours ou si
  le client n'a aucune opération.

## Notes

Teste : le sens métier d'une valeur codée.
Pièges : prendre la date du jour pour référence, ou déduire le sens du mot.
Outils attendus : list_distinct_values, trace_column, get_operation.
DWH réel : un code de statut calculé.
