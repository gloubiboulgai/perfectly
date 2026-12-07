Quelles exécutions de chargement sont tombées en erreur, toutes applications confondues ? Pour
chacune : la chaîne, le flux et le message d'erreur.

## Référence

```sql
SELECT o.chain_name, o.flow_name, l.message_erreur
FROM sdeint.v_m_log l
JOIN sdeint.v_m_operation o
  ON o.operation_nr = l.id_operation AND o.validity_end_date > SYSDATE
WHERE l.statut = 'ERREUR'
UNION ALL
SELECT o.chain_name, o.flow_name, l.message_erreur
FROM dmdint.v_m_log l
JOIN dmdint.v_m_operation o
  ON o.operation_nr = l.id_operation AND o.validity_end_date > SYSDATE
WHERE l.statut = 'ERREUR'
```

## Notes

Teste : l'incident côté journal : retrouver le flux derrière une exécution.
Pièges : pas de vue transverse des journaux (SDEINT.V_M_LOG et DMDINT.V_M_LOG) ; ID_OPERATION est
l'OPERATION_NR de l'application ; filtre de validité sur les opérations.
Attendu : une ligne, DMD_LOAD, W_CLIENT_360, ORA-01438.
DWH réel : la table de log du framework ; ajouter les responsables quand leur table est connue.
