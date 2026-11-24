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
