Combien de clients compte chaque segment aujourd'hui ?

## Référence

```sql
SELECT segment, COUNT(*) AS nb_clients
FROM dmdint.v_d_tiers
GROUP BY segment
```

## Notes

Teste : un comptage simple, sur la bonne table.
Piège : compter dans V_P_TIERS sans DT_FIN = 9999-12-31 compte 71 clients deux fois.
Attendu : PARTICULIER 300, PRO 150, PREMIUM 50.
Outils attendus : search_objects, describe_table, run_select.
DWH réel : un comptage sur une dimension historisée.
