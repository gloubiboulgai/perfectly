D'où viennent les données de W_CLIENT_360, depuis les sources applicatives ? Donne le chemin
complet.

## Référence

- Niveau 1 : D_TIERS et F_OPERATION (chaîne DMD_LOAD).
- Niveau 2 : P_TIERS, qui alimente D_TIERS et F_OPERATION, et P_FLUX, qui alimente F_OPERATION
  (chaîne SDE_LOAD).
- Niveau 3, les origines : TIERS et MOUVEMENT, en zone SDA (copie du système source).
- Ce sont les seules sources en vigueur.

## Notes

Teste : le lignage amont de bout en bout, à travers les trois zones.
Piège : P_ANCIEN, source de F_OPERATION jusqu'en 2020, n'en fait plus partie.
Outils attendus : get_dependencies (up).
DWH réel : une table de restitution, remontée jusqu'au SDA.
