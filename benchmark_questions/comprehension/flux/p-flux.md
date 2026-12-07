Que fait le flux P_FLUX ?

## Référence

- Une opération (n° 2 de la chaîne SDE_LOAD), qui lit SDAINT.V_MOUVEMENT et écrit
  SDETRG.P_FLUX.
- Elle ne garde que les mouvements datés jusqu'à la date de traitement #PNDATE#.
- Elle recopie sans calcul : ID_MOUVEMENT devient ID_FLUX, DATE_MOUVEMENT devient DT_DEB, DT_FIN
  vaut 9999-12-31 ; montant, devise et type sont inchangés.
- P_FLUX alimente ensuite STG_FLUX (SDE_LOAD) et F_OPERATION (DMD_LOAD).

## Notes

Teste : un flux simple : entrée, filtre, sortie, et sa place dans le lignage.
Complément : LIBELLE n'est pas repris ; chargement quotidien (DAILY).
Outils attendus : describe_operation ou list_operations, get_operation, get_dependencies.
DWH réel : un flux SDE d'une seule opération.
