Documente DMDINT.V_F_OPERATION : son grain, sa clé, et d'où vient chacune de ses colonnes.

## Référence

- Une ligne par opération bancaire ; clé ID_OPERATION_FACT. La vue expose DMDTRG.F_OPERATION,
  alimentée par l'opération 2 de DMD_LOAD (flux F_OPERATION).
- Sources : SDEINT.V_P_FLUX, joint sur ID_TIERS à la version courante de SDEINT.V_P_TIERS
  (DT_FIN = 9999-12-31), pour les flux jusqu'à #PNDATE#.
- ID_OPERATION_FACT vient de P_FLUX.ID_FLUX ; DATE_OPERATION de P_FLUX.DT_DEB ; TYPE_OPERATION
  de P_FLUX.TYPE_MOUVEMENT ; ID_TIERS, ID_COMPTE, MONTANT et DEVISE sont recopiés de P_FLUX.
- SEGMENT vient de P_TIERS : c'est le segment courant du client, pas celui qu'il avait à la date
  de l'opération.

## Notes

Teste : la rétro-doc complète d'une table, colonne par colonne, à partir du code.
Complément : MONTANT n'est pas signé, le sens vient de TYPE_OPERATION ; ni PAYS ni nom du client
(les lire dans V_D_TIERS).
Outils attendus : describe_table, check_grain, trace_column, get_operation.
DWH réel : une table de faits d'un datamart.
