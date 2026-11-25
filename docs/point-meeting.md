# Point d'avancement vivia

## Fait cette semaine

- **Outils MCP allégés** : certains outils renvoyaient trop de contexte (remonté par les développeurs). Sortie en Markdown au lieu de JSON : moins de tokens pour la même table, donc plus d'informations utiles par appel et plus de flood de contexte.
- **Fiches projets** quasi finalisées, même structure pour les trois : rétro-doc, analyse d'impact, text-to-SQL (`docs/`).
- **Évaluation du toolset v1** : [X %] de bonnes réponses sur [N] retours des développeurs.

## En cours

- **Analyse d'impact (lineage colonne)** : graphe calculé à partir du SQL des opérations et des vues, environ 90 % des colonnes avec une source. Transverse : analyse d'impact, analyse d'incident, origine des colonnes pour la rétro-doc. Reste à vérifier la justesse des liens sur un échantillon.
- **Rétro-doc** : architecture cible définie (une passe LLM par opération, glossaire appliqué par le code, clé primaire contrôlée). Code en cours de réécriture.
- **Golden dataset** : les échanges sont des sessions, pas des questions isolées. Une relance du type « maintenant, fais-en une doc technique » n'a pas de sens sans le contexte précédent. Il faut reconstruire le bon contexte pour chaque tour évalué ; piste : réécrire chaque relance en question autonome (`docs/roadmap.md`, § 0.3).

## Bloqué

- **Optimisation de code** : plus compliqué que prévu. Il faut exécuter des flux entiers (création de tables), pas seulement des requêtes, sans toucher aux environnements d'acceptation et de production. En attente des conseils d'un analyste développeur.

---

## Conseils pour le meeting

**Ordre.**

1. Ouvrir par les outils allégés : c'est une réponse directe à un retour des développeurs.
2. Enchaîner sur le chiffre d'évaluation.
3. Puis l'analyse d'impact, présentée comme une brique commune à plusieurs usages, pas comme un projet de plus.
4. Le bloqué en dernier, avec une demande précise.

**Formulations.**

- **Analyse d'impact** : dire « 90 % des colonnes ont une source identifiée », pas « ça marche ». La justesse n'est pas encore vérifiée ; le dire avant qu'on le demande.
- **Chiffre d'évaluation** : donner le périmètre avec le chiffre (v1, combien de retours, quels types de questions). Un chiffre sans périmètre sera retenu comme une promesse.
- **Text-to-SQL** : parler d'aide aux développeurs SQL, qui relisent le SQL produit. Éviter « le métier pose ses questions » et toute idée de réponse sans relecture.
- **Golden dataset** : le présenter comme la condition pour mesurer les progrès, pas comme un retard.
- **Optimisation** : formuler une demande, pas une difficulté. Par exemple : « J'ai besoin d'un environnement où exécuter un flux complet sans risque pour l'acceptation et la production : qui peut m'aider, et d'ici quand ? »

**À éviter.** Annoncer des dates de livraison pour la rétro-doc ou l'optimisation tant que l'architecture et l'environnement ne sont pas fixés.

---

## Antisèche : comment marche le lineage colonne

Détail complet : `docs/lineage.md`. Code : `src/vivia/lineage/`, `src/vivia/lineage_coverage.py`.

- **D'où viennent les données ?** Du SQL réellement exécuté : `V_M_OPERATION` (SQL des opérations ETL) et le texte des vues (`ALL_VIEWS`). Pas de `V_M_TRAC_DATA` : elle déclare des tables, pas des colonnes, et elle est saisie à la main.
- **Avec quoi ?** sqlglot, un parseur SQL open source, en dialecte Oracle. Aucun LLM : le calcul est déterministe, le même SQL donne toujours le même graphe.
- **Que fait-il sur une requête ?** Pour chaque colonne écrite (`INSERT`, `MERGE`, `UPDATE`, `CREATE AS`), il suit l'expression à travers alias, CTE, sous-requêtes, `UNION` et `CASE`, jusqu'aux colonnes des tables lues. Une constante (`'Inconnu'`, `SYSDATE`, `#PNDATE#`) ne crée pas de lien.
- **Comment gère-t-il le SQL du framework ?** Le SQL est préparé avant d'être analysé :
  - les gabarits `#NOM#` sont masqués, ou remplacés quand ils nomment une table ou un schéma connu ;
  - `(+)` et les préfixes `C0$`/`CX$` sont retirés ;
  - les `SELECT *` sont développés avec `ALL_TAB_COLUMNS`, et un `INSERT` sans liste de colonnes est rangé par position.
- **Et les tables sans schéma ?** Résolues par convention : d'abord le schéma `*TRG`, puis la vue INT (`V_<table>`, `$C`, `$V`, `$CV`), sinon le premier schéma trouvé. C'est la principale source d'erreur possible.
- **Comment on passe d'une requête à une chaîne complète ?** Un batch (`vivia-lineage-coverage`) analyse toutes les opérations et toutes les vues. Il écrit une arête par lien `SCHEMA.TABLE.COLONNE → SCHEMA.TABLE.COLONNE`, avec la chaîne, le flux, l'opération et la nature du lien : valeur, filtre ou niveau table (`artifacts/lineage/edges.csv`). Les vues relient les tables entre elles, donc une chaîne SDA → SDE → INT → DMD se suit sans trou.
- **Comment on l'interroge ?** Outils `trace_column` (vers l'amont) et `find_impacts` (vers l'aval), niveau par niveau. Les boucles des chargements incrémentaux (T lit T) ne sont suivies qu'une fois. Chaque lien nomme son opération, et `get_operation` montre le SQL.
- **Quels chiffres ?** Au 24/11 : environ 90 % des colonnes écrites ont au moins une source ; environ 18 % des opérations sont du PL/SQL, ignoré.
- **C'est juste ?** Pas encore vérifié. 90 % mesure la couverture, pas la justesse. Prochaine étape : relire un échantillon d'opérations avec un data engineer.
- **Qu'est-ce qu'il ne voit pas ?**
  - le PL/SQL (`BEGIN…END`, `EXECUTE IMMEDIATE`), le SQL dynamique et les chargements hors framework ;
  - le détail des filtres : une colonne de filtre ou de jointure est reliée à toute la table qu'elle filtre (lien « filtre »), sans dire quelle condition ;
  - les colonnes derrière un `SELECT *` sur une table hors dictionnaire : repli au niveau table (lien « niveau table ») ;
  - la nature du calcul : le graphe dit « vient de », pas « copie » ou « somme ». Le détail est dans `get_operation`.
- **Il est à jour ?** C'est une photo datée du dernier run complet. Les outils affichent la date. Fréquence de relance à décider : chaque nuit, ou seulement les opérations modifiées.
- **À quoi ça sert, concrètement ?**
  - impact d'une évolution avant mise en production ;
  - origine d'un chiffre faux pendant un incident ;
  - origine des colonnes pour la rétro-doc ;
  - écarts avec `V_M_TRAC_DATA` ;
  - traçabilité des données de risque (BCBS 239).
