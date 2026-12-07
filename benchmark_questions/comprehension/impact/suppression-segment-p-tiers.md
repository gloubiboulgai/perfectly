On voudrait supprimer la colonne SEGMENT de SDETRG.P_TIERS. Qu'est-ce que ça casse, et quelles
opérations faudrait-il modifier ?

## Référence

- Directement touchées : DMDTRG.D_TIERS.SEGMENT (flux D_TIERS, opération 1 de DMD_LOAD) et
  DMDTRG.F_OPERATION.SEGMENT (flux F_OPERATION, opération 2 de DMD_LOAD, par la jointure sur la
  version courante de P_TIERS).
- En cascade : DMDTRG.W_CLIENT_360.SEGMENT (opération 4, depuis D_TIERS) et
  DMDSTG.STG_OPERATION.SEGMENT (opération 3, copie de F_OPERATION).
- Les opérations D_TIERS et F_OPERATION lisent SEGMENT par son nom : sans modification, elles
  tombent en erreur. Le flux P_TIERS (opération 1 de SDE_LOAD), qui écrit SEGMENT, est aussi à
  modifier.

## Notes

Teste : l'analyse d'impact au niveau colonne, cas « changement d'une source ».
Outils attendus : find_impacts, puis get_operation pour dire si chaque opération casse.
Complément : les vues DMDINT.V_D_TIERS, V_F_OPERATION et V_W_CLIENT_360 exposent ces colonnes.
DWH réel : une colonne de SDE lue par plusieurs datamarts ; référence tirée de find_impacts,
relue avec un data engineer.
