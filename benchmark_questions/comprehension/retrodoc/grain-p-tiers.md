Quel est le grain de SDETRG.P_TIERS, et quelle est sa clé ?

## Référence

- Une ligne par version d'un client : la table est historisée (SCD2) par DT_DEB et DT_FIN.
- ID_TIERS seul n'est pas une clé : un client qui a changé de segment a plusieurs lignes.
- La clé est (ID_TIERS, DT_DEB), ou (ID_TIERS, DT_FIN), unique aussi ; la version courante est
  celle où DT_FIN = 9999-12-31.

## Notes

Teste : grain et clé vérifiés sur les données, pas devinés sur le nom.
Complément : 71 clients ont deux versions.
Outils attendus : describe_table, check_grain (ID_TIERS, puis ID_TIERS et DT_DEB).
DWH réel : une table P_ historisée.
