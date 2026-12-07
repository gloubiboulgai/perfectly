Pour chaque flux qui a déjà tourné, toutes applications confondues : sa chaîne, son nom, le
statut de sa dernière exécution et sa durée en minutes, arrondie à l'entier.

## Référence

```sql
WITH executions AS (
  SELECT o.chain_name, o.flow_name, l.dt_debut, l.dt_fin, l.statut
  FROM sdeint.v_m_log l
  JOIN sdeint.v_m_operation o
    ON o.operation_nr = l.id_operation AND o.validity_end_date > SYSDATE
  UNION ALL
  SELECT o.chain_name, o.flow_name, l.dt_debut, l.dt_fin, l.statut
  FROM dmdint.v_m_log l
  JOIN dmdint.v_m_operation o
    ON o.operation_nr = l.id_operation AND o.validity_end_date > SYSDATE
)
SELECT chain_name, flow_name, statut, ROUND((dt_fin - dt_debut) * 1440) AS duree_min
FROM (
  SELECT e.*,
         ROW_NUMBER() OVER (PARTITION BY chain_name, flow_name ORDER BY dt_debut DESC) AS rang
  FROM executions e
)
WHERE rang = 1
```

## Notes

Teste : l'état du run, flux par flux.
Pièges : deux journaux ; la dernière exécution, pas n'importe laquelle (W_CLIENT_360 a une erreur
plus ancienne) ; D_TIERS et STG_OPERATION n'ont jamais tourné.
Attendu : 5 flux, tous OK : P_TIERS, P_FLUX, STG_FLUX (8 min), F_OPERATION (6), W_CLIENT_360
(46).
DWH réel : même requête sur la table de log ; borner à la dernière nuit.
