Que fait la chaîne DMD_LOAD, dans quel ordre, et de quoi dépend-elle ?

## Référence

- Quatre flux, une opération chacun, dans cet ordre : D_TIERS (1), F_OPERATION (2),
  STG_OPERATION (3), W_CLIENT_360 (4).
- D_TIERS : la dimension client (version courante de P_TIERS) ; F_OPERATION : les opérations,
  avec le segment du client ; STG_OPERATION : une copie de F_OPERATION jusqu'à #PNDATE# ;
  W_CLIENT_360 : une ligne par client, avec ses agrégats, son canal préféré, son statut et son
  score de risque.
- Ses seules sources hors de la chaîne sont P_TIERS et P_FLUX, produites par SDE_LOAD : elle
  passe après SDE_LOAD.

## Notes

Teste : une chaîne : ses flux, leur rôle, leur ordre, ses dépendances.
Piège : P_ANCIEN, ancienne source de F_OPERATION dans V_M_TRAC_DATA, validité terminée en 2020.
Outils attendus : list_operations, describe_operation, get_dependencies ; delegate_task possible
(un flux par sous-agent).
DWH réel : une chaîne de datamart de 5 à 10 flux.
