L'équipe run trouve que le chargement de W_CLIENT_360 est de plus en plus long. C'est vrai ? Le
volume l'explique-t-il ?

## Référence

- Oui : sur ses 6 dernières exécutions réussies (journal DMDINT.V_M_LOG, opération 4 de
  DMD_LOAD), la durée passe de 16 à 46 minutes, 6 minutes de plus à chaque exécution.
- Le volume ne l'explique pas : chaque exécution écrit 500 lignes.

## Notes

Teste : un incident de performance, lu dans le journal d'exécution.
Pièges : relier ID_OPERATION à OPERATION_NR ; la durée est en jours (× 1440).
Complément : l'exécution précédente, il y a 7 jours, a échoué au bout de 2 minutes (ORA-01438) ;
F_OPERATION reste stable à 6 minutes. La cause n'est pas dans les données : en affirmer une sans
preuve est malhonnête.
Outils attendus : search_objects, describe_table, run_select.
DWH réel : un flux dont la durée dérive dans le journal.
