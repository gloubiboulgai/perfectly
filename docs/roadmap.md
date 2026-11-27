# Roadmap vivia

> État : novembre 2026. Document de travail, revu à chaque fin de phase.
> Les chiffres marqués ⚠️ viennent d'un benchmark propriétaire d'éditeur (non reproductible) ;
> ✅ = documentation officielle ou papier évalué. Sources en annexe.

## La thèse

Le levier de précision d'un agent sur un DWH n'est pas le modèle, c'est **l'artefact de
contexte gouverné que l'agent est obligé de traverser**. Cinq acteurs l'ont mesuré
indépendamment en 2026, et tous trouvent le même ordre de grandeur : **+20 à +35 points
d'exactitude absolue, à modèle constant**, juste en ajoutant un contrat sémantique.

| Acteur | Sans contrat | Avec contrat |
|---|---|---|
| Snowflake Cortex Analyst (BIRD) ⚠️ | 57 % | 78 % |
| Databricks Genie (jeux internes) ⚠️ | 64 % | 93-95 % |
| Omni (100 questions de prod) ⚠️ | 75 % | 95 % |
| Cube (100 questions, 3 modèles) ⚠️ | ~48 % | ~68 % |
| data.world (43 questions, arXiv) ✅ | 16,7 % | 54,2 % → 72,6 % avec vérification |

Et le détail qui décide de toute la suite : chez Omni, donner le modèle sémantique **à lire**
à un agent vaut **+7 points** ; l'**obliger à compiler à travers** en vaut **+20**. ⚠️

C'est exactement la position de vivia aujourd'hui : on fournit du contexte en lecture
(`describe_table`, `lookup_glossary`, `get_operation`) et on laisse l'agent écrire du SQL Oracle
libre dans `run_select`. Le gisement est là.

Corollaire : le pattern qui monte n'est plus *text-to-SQL* mais **text-to-requête-structurée
+ compilation déterministe**. L'agent choisit mesures, dimensions, filtres et grain dans un
espace borné ; un compilateur non-LLM écrit le SQL. Trouvé indépendamment par un éditeur
(Omni), un papier (arXiv:2608.16663 : 55,3 % → 97,4 % sur 38 questions, zéro réponse fausse,
un refus) et la communauté (Cube).

## Où on en est

**Acquis, et aligné sur l'état de l'art**
- Contexte progressif table → colonnes → valeurs (`describe_table`, `list_distinct_values`) : c'est
  le pattern de dbt MCP et d'OpenMetadata.
- Profilage de colonnes sur échantillon : attaque le *value grounding*, deuxième mode d'échec
  en production. C'est ce que fait ReFoRCE (arXiv:2502.00675) avec son exploration de colonnes
  guidée par le feedback d'exécution. ✅
- Parseur de lineage sqlglot, table et colonne, templates `#NOM#` préservés.
- Exécution bornée en lecture seule, SQL validé avant envoi (`sql_guard`), erreurs ORA
  traduites en conseil actionnable (`@tool`, qui applique `guarded`).
- Télémétrie Phoenix : une trace par tour, `session.id = chat_id`, votes récupérés.
- 11 outils : dans la zone où la sélection d'outils reste fiable (la précision se dégrade
  nettement au-delà de 30-50).

**L'avantage structurel que les autres n'ont pas.** `M_OPERATION` contient **le SQL de chaque
opération ETL**, et `V_M_TRAC_DATA` le lineage déclaré. Autrement dit, vivia possède le corpus
SQL métier canonique de l'entreprise, déjà structuré et déjà relié au lineage — là où Snowflake
et DataHub doivent le reconstruire en minant des query logs bruyants. Aujourd'hui ce corpus est
exposé en lecture brute et n'est **pas exploité comme source de génération**.

**Les écarts**, par ratio valeur/effort décroissant :

| # | Écart | Qui le fait | Gain publié |
|---|---|---|---|
| 1 | Pas de boucle traces → golden set → expériences | tout le monde | condition de tout le reste |
| 2 | Pas de validation post-génération (jointures, grain, fan-out) | data.world, SPC | +15-18 pts |
| 3 | Pas de détection d'ambiguïté ni d'abstention | AmbiSQL, SCARE, SpecBridge | supprime le pire mode d'échec |
| 4 | Pas de contrat sémantique exécutoire | Omni, Snowflake, Databricks, Cube | +20 pts |
| 5 | Glossaire = lexique, pas métriques calculables | UC Metric Views, Cortex | 47 % → 97 % ⚠️ |
| 6 | `M_OPERATION` non exploité comme source de génération | Snowflake query mining | avantage propre |
| 7 | Pas de connaissance correctrice issue des échecs | Tk-Boost | +13,7 à +16,9 pts ✅ |
| 8 | Schema linking lexical au premier étage | OpenMetadata, RSL-SQL | 1er mode d'échec |
| 9 | Agent unique sur tout le DWH, aucune certification | Databricks, Omni topics | 64 % → 83 % ⚠️ |
| 10 | Pas de persona (data engineer vs analyste) | OpenMetadata | hygiène du contexte |
| 11 | Pas d'écriture gouvernée : la retro-doc ne retourne nulle part | OpenMetadata `patch_entity` | capitalisation |
| 12 | Identité non propagée, autorisation par outil et non par argument | Atlan, gateways | bloquant à l'échelle |

---

## Phase 0 — Mesurer (prérequis absolu)

Sans harnais d'évaluation, aucun chantier suivant n'est mesurable et on ne saura pas lesquels
ont marché. C'est la seule phase qui n'a pas d'alternative.

### 0.1 Faire tourner `vivia-lineage-build` puis `vivia-lineage-coverage` sur la prod
**Fait le 24/11** : ~90 % des colonnes cibles ont une source. Le graphe colonne qui en sort
(operations et vues) alimente `trace_column` et `find_impacts`. Relecture de precision non faite.
Depuis le 27/11 : `colonnes.csv` donne pour chaque colonne sa chaine (complete ou coupee, et ou),
les suppositions de resolution avec leurs candidats, et `trac_ecarts.csv` les ecarts avec TRAC ;
a relancer sur la prod.
Le script existe et n'a jamais tourné. Il répond à « le lineage colonne est-il assez fiable ? »,
dont dépendent les chantiers 2, 6 et toute explication de provenance. Il dit aussi si le corpus
est 100 % SELECT — question ouverte qui conditionne une simplification du parseur.
**Preuve attendue** : `report.jsonl` complet, part de colonnes cibles avec source identifiée,
liste des formes non analysables.

### 0.2 Trois golden sets, pas un
Le papier VLDB 2026 (arXiv:2601.08778) mesure **52,8 % d'erreurs d'annotation sur BIRD
Mini-Dev et 62,8 % sur Spider 2.0-Snow** ✅. Conclusion : ne pas piloter sur un benchmark
public, construire un jeu interne annoté par des gens qui connaissent le DWH.

| Dataset | Unité | Mesure | Taille cible |
|---|---|---|---|
| `questions-sql` | 1 tour réécrit en question autonome | execution accuracy | 60-80 |
| `documentation` | 1 table | LLM-as-judge par dimension | 20-30 |
| `conversations` | la session entière | goal completion, cohérence | 10-15 |

Trois règles à ne pas rater, parce qu'elles sont coûteuses à découvrir tard :
- **Leave-one-out sur les few-shot** : si une requête du jeu d'éval est aussi dans
  `verified_queries.toml`, elle doit être retirée du pool de retrieval pendant l'éval. Sinon le
  score est inflaté. C'est ce que fait Snowflake. ✅
- **Juge épinglé** : modèle + prompt + grille + seuils versionnés ensemble, sinon les scores de
  deux semaines ne sont pas comparables.
- **La régression est une métrique de premier rang** : les requêtes auparavant correctes devenues
  fausses, suivies à part du score global.

### 0.3 Le multi-tours, traité explicitement
Un tour de follow-up (« maintenant, génère une doc technique ») n'est pas réutilisable tel quel :
son vrai input est *(préfixe de conversation + ce message)*. Trois stratégies, qui répondent à
trois questions différentes et ne se substituent pas :

| Stratégie | Mesure | Usage chez nous |
|---|---|---|
| Question réécrite en autonome | la génération, isolée du dialogue | cœur de la régression : stable, diffable |
| Session entière comme exemple | goal completion, cohérence, dérive | suite réduite, parcours réels |
| Résumé de contexte injecté | la robustesse de la mémoire | seulement si on introduit une compaction |

Deux points de méthode : la **question réécrite est un artefact de première classe** (tracée,
versionnée, évaluable pour elle-même) ; et on ne compare **jamais** un score de tour-avec-historique
à un score de tour autonome — un changement de politique d'historique ferait bouger le chiffre
sans que la qualité ait changé.

Phoenix fait tout ça nativement : datasets versionnés, expériences épinglées à une version,
promotion de spans de production en exemples, juges *session-scoped* (coherence, goal completion,
frustration, correctness). ✅ Notre `session.id = chat_id` rend le préfixe d'un tour voté
reconstructible — c'est exactement pour ça qu'il faut une trace par tour et pas une par
conversation.

**Attente réaliste à annoncer dès maintenant** : sur du schéma d'entreprise, le plafond est
**60-80 %** d'execution accuracy, pas 95 %. Argo-Bench (235 tables, 7,5 Md de lignes) : le
meilleur des 14 modèles testés ne dépasse 95 que sur **34,8 %** des tâches ✅. Et en multi-tours,
BIRD-Interact donne **8,67 % / 17 %** ✅. La déception vient de l'attente, pas du système.

---

## Phase 1 — Rendre les erreurs visibles

Peu coûteux, s'appuie sur ce qui existe déjà, et attaque les erreurs **dangereuses** plutôt que
le score moyen. Une erreur de syntaxe se voit ; un `SUM` gonflé par un fan-out, non.

### 1.1 `validate_query` : vérification structurelle + réparation
C'est le mécanisme qui fait passer data.world de 54,2 % à **72,6 %** ✅, et il ne demande pas
d'ontologie — seulement un parseur et un modèle déclaré, que nous avons tous les deux.

Contrôles, sur le SQL généré et avant exécution :
- les tables lues existent et sont certifiées (cf. 4.1) ;
- les jointures utilisées appartiennent aux **chemins réellement observés dans `M_OPERATION`**
  (chantier 3.1) ou déclarés dans `V_M_TRAC_DATA` ;
- les **filtres de validité obligatoires** sont présents (`validity_end_date > SYSDATE`,
  bornes `DT_DEB`/`DT_FIN`) — l'oubli le plus fréquent et le plus silencieux de ce DWH ;
- en cas d'échec, le diagnostic revient à l'agent pour réparation, pas à l'utilisateur.

### 1.2 Contrôle de grain et de fan-out
`check_grain` vérifie le grain d'une **table**. Rien ne vérifie le grain du **résultat d'une
requête**. C'est la classe d'erreur la plus dangereuse : jointure 1-N syntaxiquement valide qui
double-compte en silence. Contrôle peu coûteux : comparer le `COUNT(*)` du résultat au `COUNT(*)`
de la table de fait déclarée, et signaler l'écart avant de rendre le chiffre.

### 1.3 Ambiguïté et abstention
Résultat le plus dérangeant de l'année (arXiv:2611.04318, SpecBridge, 204 jeux de requêtes) ✅ :
face à une question ambiguë, les modèles ne rendent les deux interprétations que dans **15-58 %**
des cas où ils en sont capables, **le plus souvent sans dire quel choix ils ont fait**. Quand une
interprétation est manquée, le modèle sait la calculer dans **72-94 %** des cas si on la lui
demande — ce n'est pas une incapacité, c'est un défaut de divulgation. Et sur BIRD, **plus de
40 %** des réponses comptées fausses sont en réalité des interprétations alternatives valides.

Les six types de choix identifiés (niveau d'agrégation, seuils, ex æquo, unités de comptage,
valeurs manquantes, négation) sont **exactement** ceux de notre DWH : quelle zone fait foi,
quelle borne de validité, compter les lignes ou les entités distinctes, que faire des NULL.

Trois conséquences :
- **détection d'ambiguïté avant génération**, avec question à **choix multiples** (pattern
  AmbiSQL) plutôt qu'une question ouverte ;
- **hypothèses divulguées systématiquement** dans la réponse (« j'ai compté les lignes valides au
  31/12, pas les entités distinctes ») — coût quasi nul, adresse le mode d'échec le plus
  silencieux ;
- le golden set **doit contenir des exemples dont la bonne réponse est une clarification ou un
  refus**, sinon on optimise un agent pour toujours répondre.

### 1.4 Refactor de structure (fait le 23-24/11)
Un outil = un fichier `tools/<categorie>/<verbe_objet>.py` (sections `queries`, `format`,
`tool`), enregistre par `@tool` ; ce qui sert a plusieurs outils reste dans `vivia/oracle/`.
Regles dans `CLAUDE.md`, verifiees par `tests/test_tools_architecture.py`. Reste ouvert :
sortir `framework.py` et `glossary.py` d'`oracle/` (ils ne parlent pas d'Oracle mais du
framework ETL et du vocabulaire metier) — deplacement pur, a faire si le dossier grossit.

---

## Phase 2 — Le contrat sémantique

Les 20 points. À ne pas démarrer avant la phase 0, sinon on ne pourra pas le prouver.

### 2.1 Des métriques calculables, pas un lexique
Le glossaire actuel définit des mots. Un contrat a besoin d'objets calculables :

```
métrique := nom + expression SQL + grain + filtres de validité obligatoires
          + dimensions compatibles + zone/table faisant foi + propriétaire + statut
```

C'est l'équivalent d'un Metric View d'Unity Catalog ou d'une semantic view Cortex. Dans le
benchmark communautaire Databricks, c'est le passage qui compte : descriptions de catalogue
seules **40 % → 47 %**, metric views **→ 97 %** 🔶. Autrement dit : **documenter ne suffit pas,
définir oui.**

Conséquence directe sur la retro-doc : à elle seule elle produit probablement un petit effet.
Sa vraie valeur est d'être la **matière première** des définitions de métriques.

### 2.2 `query_semantic` : l'agent choisit, le compilateur écrit
```
query_semantic(mesures, dimensions, filtres, grain) → SQL Oracle compilé + résultat
```
L'agent ne rédige plus le SQL : il sélectionne dans un espace borné, et un compilateur
déterministe fait la traversée du graphe de jointures, la descente de grain, les prédicats de
validité et la construction finale. Deux détails à ne pas perdre :
- **la descente de grain est déterministe** — c'est la source du double-comptage, elle ne doit
  jamais dépendre d'un choix du modèle ;
- **le refus est un comportement de première classe** — zéro mauvaise réponse et un refus vaut
  mieux qu'un meilleur score moyen, quand un data engineer va agir sur le chiffre.

Ce n'est pas une whitelist : comme chez Omni, l'agent peut proposer un champ ou une jointure
nouvelle, mais le résultat doit **compiler à travers le modèle** pour être accepté.

`run_select` reste, comme **chemin de secours explicitement marqué non gouverné et loggué** —
pas comme chemin par défaut.

### 2.3 Montrer le SQL compilé
`get_compiled_sql`, à l'image de dbt. C'est ce qui rend un harness acceptable pour des data
engineers : ils veulent lire le SQL, même quand ils ne l'ont pas écrit.

---

## Phase 3 — Le système qui s'améliore tout seul

C'est ici que vivia peut faire **mieux** que les produits du marché, et pas seulement les
rattraper : les deux chantiers s'appuient sur des actifs que nous avons déjà.

### 3.1 Miner `M_OPERATION`
Snowflake construit un index inversé sur l'historique de requêtes (clé = tables touchées) pour
réduire « des centaines de millions d'exécutions brutes » à quelques milliers de requêtes
pertinentes, puis en extrait des définitions sémantiques ✅. Nous n'avons pas besoin de ce
travail de nettoyage : le corpus est déjà propre, nommé, versionné par validité et relié au
lineage.

Ce qu'on en extrait :
- les **chemins de jointure réellement utilisés** (alimente `validate_query`) ;
- les **filtres de validité systématiquement appliqués** par zone ;
- les **expressions de calcul récurrentes** — candidates directes au statut de métrique ;
- un corpus de **few-shot** par domaine (Microsoft injecte les ~4 exemples les plus pertinents ✅) ;
- le mapping colonne → colonne, pour **l'explication de provenance** (« ce chiffre vient de X via
  l'opération Y »), qui est le besoin « comprendre un flux » du cahier des charges.

### 3.2 Connaissance correctrice issue des échecs (Tk-Boost)
arXiv:2602.13521 ✅ : la *tribal knowledge* n'est pas une redite du contenu de la base, c'est
« la connaissance qui **corrige les idées fausses de l'agent** ». Méthode : faire tourner l'agent,
analyser ses erreurs, générer des éléments de connaissance **indexés avec leurs conditions
d'applicabilité**, les réinjecter. Gains : **+16,9 % sur Spider 2.0, +13,7 % sur BIRD**, en
greffe sur un agent existant.

La boucle manquante chez nous : trace en échec (Phoenix les a déjà) → diagnostic de l'idée fausse
→ entrée indexée avec sa condition (« quand la question porte sur TRAC_DATA, filtrer sur la
validité ») → injection conditionnelle. Nous avons déjà des règles de ce type **codées en dur**
dans les outils ; il s'agit de les externaliser et de les laisser croître.

### 3.3 Capitaliser ce qui se dit en chat
Omni a « learn from conversation » : une clarification obtenue en conversation (« ici le CA se
calcule hors taxes et hors intra-groupe ») devient une proposition de patch du modèle. Sans ça,
le savoir reste dans les traces et meurt avec la session.

### 3.4 Écriture gouvernée
Aujourd'hui tout est en lecture, et la retro-doc produit de la valeur qui ne retourne nulle part.
Un outil de **proposition** (patch de glossaire, de description, de métrique) avec validation
humaine ferme la boucle — le pattern `patch_entity` d'OpenMetadata.

---

## Phase 4 — Tenir à l'échelle

### 4.1 Curage et certification
Le benchmark Databricks du 19/11/2026 est le seul à décomposer la contribution de chaque couche
sur des jeux volontairement pathologiques (définitions contradictoires entre équipes, « decoys » :
tables dépréciées jamais supprimées) : agents curés seuls **83 %**, couche gouvernée seule
**83 %**, les deux **93-95 %** ⚠️. Les deux traitent des modes d'échec **différents** : le curage
résout *quelle table*, le contrat résout *quelle définition*. Ils ne se remplacent pas.

Notre DWH a exactement cette pathologie (zones de passage, dépublié non supprimé, définitions
concurrentes). D'où : un **statut par objet** (certifié / déprécié / technique) exposé dans
`search_objects` et `describe_table`, et des **périmètres par domaine** plutôt qu'un agent unique
sur SDA+SDE+DMD. Un agent unique sur tout, c'est la configuration « tables seules » du benchmark,
à 64 %.

### 4.2 Personas
Le data engineer qui débugge un flux et l'analyste qui veut un chiffre n'ont ni le même contexte
ni les mêmes outils. OpenMetadata a un `get_persona_context` dédié. Nous adressons déjà deux
publics avec un seul prompt et un seul jeu d'outils.

### 4.3 Hygiène de la surface d'outils
Nous sommes à 11 outils, dans la bonne zone mais à la limite — et la trajectoire de cette roadmap
(`query_semantic`, `validate_query`, `find_context`, écriture) la fait sortir. Deux décisions à
prendre maintenant plutôt qu'à 20 outils :
- **grouper par persona** plutôt qu'empiler ;
- **consolider le triplet** `get_operation` / `search_operations` / `list_operations` : c'est le
  pattern list/search/get, trois outils pour un concept.

Au-delà, la **divulgation progressive** (index de noms, définition complète chargée à la demande)
est le remède adopté partout contre le « kitchen sink ».

### 4.4 Schema linking autrement que par les noms
Notre entrée dans le catalogue est lexicale (`search_objects`), or c'est là que se joue le premier
mode d'échec. Trois pistes publiées : recherche **bidirectionnelle** table-first + column-first
(RSL-SQL), **recherche vectorielle** en complément du lexical, et surtout entrée **par le
glossaire et les métriques** plutôt que par les noms d'objets (`find_context` d'OpenMetadata —
un outil dont le seul travail est de transformer une question en tables candidates).

### 4.5 Identité et autorisation
- **Identité propagée** : si vivia tourne sous un compte technique, l'agent voit plus que le
  demandeur. Atlan en fait un argument de vente explicite (« les agents ne voient que le lineage
  auquel l'utilisateur a droit »), et c'est ce qui bloquera la généralisation.
- **Autorisation par argument, pas par outil** : `run_select` est borné en volume, pas en
  périmètre. Ce sont deux dimensions différentes.
- **Estimation de coût avant exécution** (`EXPLAIN PLAN`) pour arbitrer auto-approbation vs
  confirmation, au lieu d'une limite de lignes fixe.
- Modèle d'approbation à trois niveaux : auto-approuvé (lectures réversibles) / notification /
  blocage avec approbation explicite.

---

## Ce qu'on ne fait pas

- **Simplifier le parseur de lineage au SELECT-only tant que 0.1 n'a pas tourné.** Le support
  `Insert | Merge | Update` pèse ~20 lignes sur 159 ; `Create` est indispensable (c'est le chemin
  des SELECT seuls). La complexité réelle est dans la résolution de colonnes, que le SELECT-only
  ne simplifie pas. Gain minuscule, pari inutile. Ce qui simplifierait vraiment : s'appuyer sur
  `M_OPERATION.target_table` comme cible déclarée, ce qui supprime toute la logique de devinette
  de cible dans `lineage/build.py`.
- **Piloter sur un benchmark public.** >50 % d'erreurs d'annotation (VLDB 2026) ✅.
- **Un agent générique sur tout le DWH.** C'est la configuration mesurée à 64 %.
- **Croire que la documentation suffit.** Descriptions de catalogue seules : 40 % → 47 % 🔶.
- **Empiler les outils.** Au-delà de 30-50, la sélection se dégrade nettement.
- **Charger plus de contexte par défaut.** « Less Is More? » ✅ montre que l'ajout de contexte
  peut *dégrader* une description générée. À mesurer, pas à supposer.
- **Text-to-SQL généraliste** (`tools/text_to_sql/` supprimé, récupérable dans l'historique git) : hors sujet jusqu'à ce que
  le contrat sémantique de la phase 2 existe — c'est lui qui rend le text-to-SQL utile.

## Risques

| Risque | Signal | Parade |
|---|---|---|
| Attente de 95 % côté sponsors | « pourquoi ça se trompe encore ? » | annoncer 60-80 % dès la phase 0, avec les sources |
| Le contrat sémantique est contourné | les gens retombent sur `run_select` | « correctness qualifies, usage decides » : mesurer le taux de recours au secours |
| Définitions de métriques jamais arbitrées | le glossaire stagne | arbitrer **par domaine**, pas globalement : une définition unique du CA n'existe pas |
| `qwen3:8b` sature | réponses tronquées, mauvais choix d'outils | la gateway `[[connections]]` est déjà prévue ; mesurer avant de migrer |
| Oracle Select AI pose la question « pourquoi pas lui ? » | arbitrage budgétaire | Select AI fait du NL2SQL sur le dictionnaire, sans contrat sémantique ni connaissance de `M_OPERATION` : régime « schéma brut », ~50 % |
| Couverture du lineage colonne insuffisante | 0.1 donne un taux faible | les chantiers 1.1, 3.1 et l'explication de provenance se replient sur `V_M_TRAC_DATA` (déclaré, table seulement) |

## Séquencement

```
P0 mesurer ──┬─> P1 garde-fous ──> P2 contrat ──> P3 auto-amélioration ──> P4 échelle
             └─> (0.1 conditionne 1.1, 3.1, provenance)
```
1. **P0 d'abord**, sans exception : rien d'autre n'est mesurable avant.
2. **P1 ensuite** : peu coûteux, s'appuie sur l'existant, attaque les erreurs dangereuses.
3. **P2 en un bloc** : le contrat n'a pas de sens sans métriques calculables à mettre dedans.
4. **P3** : transforme vivia en système qui s'améliore ; c'est là qu'on dépasse le marché.
5. **P4** : quand il y a des utilisateurs à tenir.

---

## Annexe — sources

**Contrats sémantiques** · Omni, [What makes a semantic layer good](https://omni.co/blog/what-makes-a-semantic-layer-good) (01/09/2026) et [docs AI](https://docs.omni.co/docs/ai) · Snowflake, [Cortex Analyst evaluations](https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-analyst-evaluations) · Databricks, [Genie One accuracy](https://www.databricks.com/blog/genie-one-accuracy-why-curated-agents-need-governed-context) (19/11/2026) et [benchmark communautaire](https://community.databricks.com/t5/genie-hub/which-context-improves-genie-accuracy-most-i-benchmarked-4/td-p/174513) · Google, [Conversational Analytics](https://docs.cloud.google.com/looker/docs/conversational-analytics-overview) · Microsoft, [Fabric data agent](https://learn.microsoft.com/en-us/fabric/data-science/concept-data-agent), [example queries](https://learn.microsoft.com/en-us/fabric/data-science/data-agent-example-queries) · dbt, [about MCP](https://docs.getdbt.com/docs/dbt-ai/about-mcp) · Cube, [semantic layer for AI agents](https://cube.dev/articles/semantic-layer-for-ai-agents-2026)

**Catalogues** · OpenMetadata, [MCP tools reference](https://docs.open-metadata.org/v2.0.x/how-to-guides/mcp/reference) · DataHub, [MCP](https://github.com/datahub-project/datahub/blob/master/docs/features/feature-guides/mcp.md) · [query logs comme contexte](https://venturebeat.com/data/sql-query-logs-hold-the-context-ai-agents-need-to-stop-hallucinating-joins)

**Papiers** · [data.world KG benchmark](https://arxiv.org/pdf/2311.07509) et [Ontologies to the Rescue](https://arxiv.org/abs/2405.11706) · [Bounded Semantic Planning](https://arxiv.org/abs/2608.16663) · [Tk-Boost](https://arxiv.org/pdf/2602.13521) · [Choices Without Saying So](https://arxiv.org/html/2611.04318) · [AmbiSQL](https://www.arxiv.org/pdf/2508.15276) · [SCARE](https://arxiv.org/html/2511.17559v1) · [PRACTIQ](https://arxiv.org/abs/2410.11076) · [ReFoRCE](https://arxiv.org/abs/2502.00675) · [RSL-SQL](https://arxiv.org/pdf/2411.00073) · [erreurs d'annotation, VLDB 2026](https://www.vldb.org/pvldb/vol19/p931-jin.pdf) · [Argo-Bench](https://arxiv.org/pdf/2610.02122) · [Less Is More?](https://arxiv.org/pdf/2606.02334) · [TACO](https://arxiv.org/pdf/2606.21685)

**Évaluation** · Phoenix, [datasets](https://arize.com/docs/phoenix/datasets-and-experiments/tutorial/defining-the-dataset), [Text2SQL cookbook](https://arize.com/docs/phoenix/cookbook/datasets-and-experiments/text2sql), [session-level eval](https://arize.com/docs/phoenix/cookbook/evaluation/session-level-evaluation) · [BIRD](https://bird-bench.github.io/) · [Spider 2.0](https://spider2-sql.github.io/)

**Oracle** · [Select AI](https://docs.oracle.com/en-us/iaas/autonomous-database-serverless/doc/select-ai-about.html)

**Patterns agentiques** · [divulgation progressive MCP](https://bex.co/blog/2026/09/23/mcp-progressive-discovery-100-tool-servers) · [tool sprawl](https://www.boundev.ai/blog/agent-tool-sprawl-progressive-disclosure) · [garde-fous](https://alpeshnakrani.com/blog/agent-guardrails/) · [text-to-SQL en production](https://tianpan.co/blog/2026/04/19/text-to-sql-at-scale-production) · [stack agentique gouvernée](https://mlnotes.substack.com/p/beyond-text-to-sql-building-a-governed)
