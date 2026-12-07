Le flux P_FLUX a échoué cette nuit. Une fois corrigé, quels flux faudra-t-il relancer derrière
lui, directement ou en cascade ? Pour chacun : sa chaîne, son nom, et son niveau (1 s'il lit
directement P_FLUX, 2 s'il lit un flux de niveau 1, etc.).

## Référence

```sql
SELECT chain_name, target_name AS flux, MIN(LEVEL) AS niveau
FROM (SELECT * FROM sqmint.v_m_trac_data_all WHERE validity_end_date > SYSDATE)
START WITH source_name = 'P_FLUX'
CONNECT BY NOCYCLE PRIOR target_name = source_name
GROUP BY chain_name, target_name
```

## Notes

Teste : l'impact d'un flux en échec, au niveau table, à travers les chaînes.
Attendu : STG_FLUX (SDE_LOAD, 1), F_OPERATION (DMD_LOAD, 1), STG_OPERATION et W_CLIENT_360
(DMD_LOAD, 2).
Outils attendus : get_dependencies (down), puis la requête sur V_M_TRAC_DATA_ALL.
DWH réel : un flux amont lu par plusieurs chaînes ; même requête.
