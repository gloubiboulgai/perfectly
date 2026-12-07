Quel est le montant net des opérations (crédits moins débits, au sens des règles du DWH) par pays
de résidence du client ?

## Référence

```sql
SELECT t.pays,
       SUM(CASE WHEN f.type_operation IN ('PAIEMENT_CB', 'PRELEVEMENT', 'RETRAIT')
                THEN -ABS(f.montant) ELSE f.montant END) AS montant_net
FROM dmdint.v_f_operation f
JOIN dmdint.v_d_tiers t ON t.id_tiers = f.id_tiers
GROUP BY t.pays
```

## Notes

Teste : une requête avec jointure et une règle métier existante, reprise plutôt qu'inventée.
Pièges : PAYS n'est pas dans F_OPERATION (jointure à V_D_TIERS) ; MONTANT n'est pas signé, la
règle est dans l'opération de W_CLIENT_360.
Complément : la somme de W_CLIENT_360.MONTANT_TOTAL par PAYS donne le même résultat.
DWH réel : une métrique dont la règle vit dans une opération.
