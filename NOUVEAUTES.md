# Nouveautés de vivia (décembre 2026)

- **Analyse d'impact plus fiable** : l'agent suit une méthode écrite pas à pas. Il peut analyser
  une table entière en une fois (« que touche un changement sur la table CLIENT ? »).
- **Source cassée** *(nouveau, encore à valider en prod)* : on donne le fichier et ses dates, et
  l'agent dit quelles chaînes vérifier, recharger, ou dépiler puis recharger.
- **D'où vient une table** : la fiche d'une table liste les flux qui l'alimentent.
- **Lignage plus juste** : une table et ses vues d'interface (`V_T`, `V_T$C`…) ne font plus
  qu'un seul nœud, même sans droit sur la table. Le lignage distingue une colonne qui sert de
  jointure d'une colonne qui sert de filtre.
- **Graphes plus lisibles** :
  - le bouton « Origines seules » ne garde que les sources premières d'une colonne ou d'une
    table, et « Colonnes finales seules » ou « Tables finales seules » vers l'aval ;
  - au survol, un lien montre son flux, son opération et sa chaîne, et une boîte montre son
    niveau ;
  - un lignage sur plusieurs chaînes est d'abord résumé par chaîne, puis on zoome sur l'une.
- **Tableaux** : chaque tableau ou graphe dit ce qu'il montre. Le SQL d'une requête est mis en
  forme et coloré : ses 3 premières lignes, la suite d'un clic. Le bloc s'ajuste au résultat.
- **Documentation** : la recherche couvre aussi la description des tables et des colonnes ; un
  flux se résume en une vue (but, séquence d'opérations, lignage).
