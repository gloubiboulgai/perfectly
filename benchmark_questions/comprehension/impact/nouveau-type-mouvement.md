La source va envoyer un nouveau TYPE_MOUVEMENT, 'VIREMENT_EMIS', pour les virements sortants.
Est-il bien traité jusqu'au datamart ?

## Référence

- Non. La valeur passe partout sans filtre : MOUVEMENT.TYPE_MOUVEMENT, puis
  P_FLUX.TYPE_MOUVEMENT, puis F_OPERATION.TYPE_OPERATION, recopiée telle quelle.
- Dans W_CLIENT_360 (opération 4 de DMD_LOAD), le montant signé n'a pas de cas pour cette
  valeur : elle tombe dans le ELSE et compte comme un crédit, alors qu'un virement sortant est un
  débit. MONTANT_TOTAL, MONTANT_MOYEN et SCORE_RISQUE sont faussés.
- Correction : ajouter 'VIREMENT_EMIS' aux types négatifs du CASE de l'opération 4.

## Notes

Teste : l'analyse d'impact « nouvelle valeur » : suivre la colonne, puis lire le code qui la
traite.
Piège : la valeur n'est rejetée nulle part, l'erreur est silencieuse.
Outils attendus : list_distinct_values, find_impacts ou trace_column, get_operation.
Complément : la valeur peut aussi devenir le CANAL_PREFERE d'un client.
DWH réel : une colonne de code lue par un CASE ou un DECODE en aval.
