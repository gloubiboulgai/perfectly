Après une erreur du flux P_TIERS, certains clients ont deux versions courantes
(DT_FIN = 9999-12-31) dans SDETRG.P_TIERS. Qu'est-ce que ça touche, et est-ce que les montants
des datamarts seront doublés ?

## Référence

- Non, les montants ne seront pas doublés : les chargements échouent avant.
- DMDTRG.D_TIERS (flux D_TIERS, opération 1 de DMD_LOAD) lit les versions courantes :
  deux lignes pour un même ID_TIERS violent la clé primaire de D_TIERS, et l'opération échoue
  (ORA-00001).
- DMDTRG.F_OPERATION (opération 2) joint chaque flux à la version courante de P_TIERS : chaque
  opération de ces clients sort deux fois, avec le même ID_FLUX, et viole la clé primaire
  ID_OPERATION_FACT. L'opération échoue aussi.
- En cascade : DMDSTG.STG_OPERATION (opération 3) et DMDTRG.W_CLIENT_360 (opération 4) ne
  sont pas rechargées correctement. Ce que contiennent ces tables dépend de la façon dont la
  chaîne s'arrête : à présenter comme une hypothèse.
- Pas touchés : SDETRG.P_FLUX et SDESTG.STG_FLUX (SDE_LOAD), qui ne lisent pas P_TIERS.
- À faire : fermer la version en trop dans P_TIERS, vérifier qu'il n'en reste plus, relancer
  DMD_LOAD.

## Notes

Teste : des doublons sur une clé de jointure, et une contrainte qui arrête le problème avant
qu'il se propage.
Piège : conclure à des montants doublés sans voir les clés primaires de D_TIERS et F_OPERATION.
Outils attendus : find_impacts, get_operation (opérations 1 et 2 de DMD_LOAD), describe_table
(clés primaires), check_grain sur SDETRG.P_TIERS par ID_TIERS avec DT_FIN = 9999-12-31.
DWH réel : sans clé primaire sur la cible, les lignes, et donc les sommes, sont bien doublées.
