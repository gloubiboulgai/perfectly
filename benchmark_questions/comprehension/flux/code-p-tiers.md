Montre-moi le code qui alimente P_TIERS, et explique-le.

## Référence

- Le seul code en vigueur : l'opération 1 de SDE_LOAD (flux P_TIERS), qui lit SDAINT.V_TIERS et
  recopie ID_TIERS, NOM, PRENOM, SEGMENT et PAYS, avec DT_DEB = DATE_CREATION et
  DT_FIN = 9999-12-31.
- Elle ne produit que des versions courantes : elle ne ferme aucune version, alors que P_TIERS
  est historisée.

## Notes

Teste : choisir la bonne version d'une opération.
Piège : une version périmée de la même opération (« Version perimee (ne plus utiliser) »,
SELECT 1 FROM DUAL, validité terminée le 01/01/2020) ; la présenter comme le code actif est faux.
Complément : DATE_NAISSANCE n'est pas reprise.
Outils attendus : list_operations, get_operation.
DWH réel : une opération qui a plusieurs versions dans V_M_OPERATION.
