Le fichier MOUVEMENT.csv reçu pour la date logique d'hier, et pour elle seule, était faux : les
montants y étaient multipliés par 100. Il est corrigé à la source. Quelles chaînes faut-il
vérifier, recharger, dépiler puis recharger ?

## Référence

- vérifier : SDE_LOAD, DMD_LOAD
- recharger : SDE_LOAD, DMD_LOAD
- dépiler : SDE_LOAD

## Notes

Teste : la décision par chaîne après une source cassée sur une date logique.
- SDE_LOAD lit le fichier (flux P_FLUX, SQMINT.V_EXPL_FLOW_SOURCES$C), DMD_LOAD en cascade
  (F_OPERATION lit P_FLUX, SQMINT.V_M_TRAC_DATA_ALL).
- Les deux ont chargé la date logique d'hier (SQMINT.V_LOAD_LOG_HEADER_ALL) : à recharger.
- P_FLUX est incrémental (REGISTER_02 = 'IN') : SDE_LOAD est à dépiler. Les flux touchés de
  DMD_LOAD sont complets (FL) : le rechargement remplace leurs données.
Pièges : TIERS.csv, lu par P_TIERS, n'est pas en cause ; dépiler DMD_LOAD sans lire le mode.
Outils attendus : run_select (V_EXPL_FLOW_SOURCES$C, puis la requête de
`references/chaines.md` du skill analyse-impact), get_code_dependencies.
DWH réel : un incident de l'Excel (chaînes, statut, décision prise). La question donne la source
et les dates logiques exactes, jamais les chaînes : c'est à l'agent de les trouver.
