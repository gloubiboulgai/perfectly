Liste les flux actifs du DWH : pour chacun, sa chaîne, sa fréquence de chargement et son nombre
d'opérations en vigueur.

## Référence

```sql
SELECT f.chain_name, f.flow_name, f.load_frequency, COUNT(o.operation_nr) AS nb_operations
FROM sqmint.v_m_flow_data_all f
LEFT JOIN sqmint.v_m_operation_all o
  ON o.chain_name = f.chain_name AND o.flow_name = f.flow_name
 AND o.validity_end_date > SYSDATE
WHERE f.validity_end_date > SYSDATE AND f.active_flag = 'Y'
GROUP BY f.chain_name, f.flow_name, f.load_frequency
```

## Notes

Teste : la doc structurée des chaînes, tirée du framework.
Piège : sans filtre de validité sur les opérations, P_TIERS compte 2 opérations au lieu de 1.
Outils attendus : search_objects, describe_table, run_select.
DWH réel : même requête ; vérifier les valeurs de LOAD_FREQUENCY.
