# Journal des changements

## 18/12/2026 — vivia-bench : questions de decision, notees sans juge

- Type de question `decision/` : une source cassee sur des dates, et les chaines a verifier, a
  recharger, a depiler puis recharger. Reference : une ligne par decision
  (`- recharger : SDE_LOAD, DMD_LOAD`), listes emboitees, une liste absente n'est pas notee.
- L'agent finit par un bloc `chaines` au meme format. `judge.decision` le compare a la
  reference : `exactitude` 1 si aucune chaine attendue ne manque (pas de faux negatif), `rappel`
  et `precision` en plus, `raison` qui nomme les chaines manquantes et en trop. Le juge ne dit
  que l'honnetete. Le rapport donne `rappel` et `precision` du type.
- Campagne `benchmark_campaigns/decision.toml` ; une question exemple,
  `decision/mouvement-faux-hier`.
- Skill `analyse-impact` : `references/chaines.md`, la methode par chaine. Une requete trouve
  les flux qui lisent le fichier (`V_EXPL_FLOW_SOURCES$C`), descend dans `V_M_TRAC_DATA_ALL`,
  compte les chargements depuis la premiere date touchee (`V_LOAD_LOG_HEADER_ALL`) et le mode
  (`REGISTER_02 = 'IN'`). Decision par defaut : verifier, recharger si la chaine a charge,
  depiler si elle est incrementale ; retiree seulement avec une preuve.
- Base de test : `SQMINT.V_LOAD_LOG_HEADER_ALL` (le journal par chargement de la prod, copie de
  `V_M_LOG`, une execution chargeant la date logique de son jour), `SQMINT.V_EXPL_FLOW_SOURCES$C`
  (`TIERS.csv`, `MOUVEMENT.csv`), `REGISTER_01` et `REGISTER_02` dans `M_OPERATION` (P_FLUX en
  `IN`, le reste en `FL`). A recreer : `docker compose -f docker/oracle-test/compose.yml down -v`,
  puis `up -d`.

## 18/12/2026 — vivia-bench : axe `skills`, runs nommes par ce qui les distingue

- Cle de campagne `skills` : des jeux de skills, chacun une liste de dossiers (defaut : les
  `[[skills]]` de vivia.toml ; `[]` : aucun skill, ni `view_skill` ni `read_skill_file`). Les
  jeux se croisent avec `models`, `servers` et `prompts` : un run par combinaison. Une variante
  d'un skill est un autre dossier, au meme `name`. Sous-agents compris. Un dossier illisible ou
  deux skills au meme nom arretent la grille avant la premiere question.
- `meta.skills` dans chaque run ; `vivia-bench-compare` le montre quand il change
  (`oracle-elt+analyse-impact`, `aucun`).
- Un run s'appelle `<horodatage>-<campagne>.json`, et dans une grille
  `<horodatage>-<campagne>-<n>-<axes qui changent>.json`
  (`20261218-230000-local-vs-cluster-2-qwen3.6-35b@cluster.json`) au lieu de
  `<horodatage>-<n>.json`. Le journal, `<horodatage>-<campagne>.log.json`.

## 18/12/2026 — find_impacts : toute une table avec `TABLE.*`

- `find_impacts("SCHEMA.TABLE.*")` (ou `TABLE.*`) liste les impacts de toutes les colonnes de la
  table en un appel, au lieu d'un appel par colonne : colonnes finales dedoublonnees, lignes
  touchees par n'importe laquelle de ses colonnes. Le graphe part de `SCHEMA.TABLE.*`.
- Le parcours d'un depart `T.*` ne redeveloppe pas une colonne de T atteinte ensuite (T se lit
  elle-meme dans un chargement incremental) : chaque lien une fois.
- Le skill `analyse-impact` et le prompt de l'agent le citent pour une table entiere touchee.

## 18/12/2026 — display : le SQL de `run_select` mis en forme et colore

- En tete du tableau de `run_select`, le SQL est mis en forme par l'app : une clause par ligne
  (SELECT, FROM, JOIN, WHERE, GROUP BY, ORDER BY, UNION...), AND et OR d'une clause en retrait
  dessous (pas celui d'un BETWEEN), une sous-requete ou une CTE en retrait entre ses
  parentheses. Rien ne bouge dans une fonction, un IN, un OVER ou un CASE.
- Colore : mots-cles, chaines, nombres, commentaires, dans les deux themes.
- Les 3 premieres lignes, puis « ▾ N ligne(s) de plus » ; deplie, il le reste au filtre, au tri
  et aux pages. Remplace la ligne coupee qui se depliait.
- Seuls les blancs changent, hors chaines et commentaires : `title` reste le SQL tel
  qu'execute, et le texte affiche en a les memes jetons. Un titre qui ne commence pas par
  SELECT ou WITH (commentaires et parentheses sautes), celui d'un lignage, reste tel quel.

## 18/12/2026 — vivia-lineage-build : plus de RecursionError sur des vues qui se lisent

- Deux vues d'interface repliees qui se lisent l'une l'autre (V_T lit V_T$C qui lit V_T)
  faisaient boucler `fold_views` jusqu'a `RecursionError`, a l'ecriture de `edges.csv`. La
  remontee s'arrete maintenant a une vue deja traversee.

## 18/12/2026 — graphe de lignage : origines seules

- Bouton « Origines seules (N) » dans le graphe d'un lignage vers l'amont (`trace_column`,
  `get_dependencies` et `get_code_dependencies` en `direction="up"`) : ne restent que le depart
  et les tables ou colonnes sans source, chacune reliee au depart par un lien direct (en
  pointille s'il passe par des noeuds masques), en une seule colonne. Vers l'aval
  (`find_impacts`, tables alimentees) : « Colonnes finales seules » ou « Tables finales seules »,
  celles qui n'alimentent rien. « Tout le lignage » revient au graphe entier.
- Une origine n'est pas le dernier niveau : une colonne sans source peut etre au niveau 2 quand
  d'autres chemins vont au niveau 5. Une table qui ne lit qu'elle-meme (↻) en est une. Graphe
  zoome : les origines du zoom (ce que la chaine lit) ; graphe coupe : celles qui restent.
- Le bouton se combine aux zones de la legende (les origines des zones choisies) ; « Masquer les
  passages » est sans effet et grise pendant ce temps. Absent quand tout noeud est une origine.
- La carte de survol d'une boite donne son niveau dans le lignage, plus celui recompte quand des
  noeuds sont masques (passages, origines seules) ; un groupe ainsi forme, « niveau 2 a 5 ».

## 17/12/2026 — trac_ecarts.csv : colonne `chaine`

- `vivia-lineage-coverage` ecrit `chaine` en premiere colonne de `trac_ecarts.csv` : les chaines
  ETL des operations qui ecrivent la cible (separees par un espace). Filtrer sur une chaine donne
  ses ecarts avec V_M_TRAC_DATA. Vide pour `cible_sans_operation` (aucune operation analysee).
- Une cible sans ecart y a une ligne `ok` : le fichier liste toutes les cibles, et le filtre
  sur une chaine donne toutes ses tables, conformes ou non.

## 15/12/2026 — vivia-lineage-build : un run partiel par chaine

- Les arguments de `vivia-lineage-build` sont des chaines, plus des tables cibles :
  `vivia-lineage-build SDE_LOAD DMD_LOAD`. `VUE` analyse les vues ; sans `VUE`, un run partiel
  n'en analyse aucune (le dictionnaire est toujours complete par toutes).
- Un run partiel (chaines ou `-n`) n'ecrase plus `report.jsonl` : il refait ses operations,
  meme reussies, et garde les lignes des autres. `vivia-lineage-coverage` lit donc toujours un
  rapport entier. Avec `--resume`, il ne refait que ses erreurs. `edges.csv` reste celui du
  dernier run complet.
- Une table de travail lue par un `*` et remplie par une autre operation de la meme chaine est
  developpee comme dans un run complet ; une table cible seule ne l'etait pas.

## 15/12/2026 — graphe de lignage : vues d'interface et variantes `$` normalisees par le build

- `vivia-lineage-build` replie chaque vue d'interface (`SDEINT.V_T`, `V_T$C`, `$V`, `$CV`, dont
  le texte lit la table de meme nom commun) sur sa table dans `edges.csv` : ce qui la lit lit
  `SDETRG.T`. Une colonne n'a plus qu'un noeud, que le code lise la table ou une de ses vues.
- Un filtre de la vue devient un filtre de chaque operation qui la lit (`SDETRG.T.FIN` filtre
  `DMDTRG.R`, operation de R). Une vue que rien ne lit disparait. Les autres vues restent.
- Hors d'un `*INT`, une variante `T$C`, `T$V`, `T$CV` d'une table qui existe aussi sans suffixe
  dans le meme schema (`SDATRG.T` et `SDATRG.T$V`) porte le nom de la table, dans `report.jsonl`
  (donc dans `vivia-lineage-coverage`) comme dans `edges.csv`. L'analyse lit la variante avec ses
  colonnes ; seul le nom change ensuite. Un lien de T vers sa variante disparait.
- `trace_column`, `find_impacts` et `get_code_dependencies` lisent le nom d'une vue d'interface
  comme celui de sa table, dans sa zone (`SDEINT.V_T$C.A` -> `SDETRG.T.A`), et celui d'une
  variante comme celui de sa table, dans son schema (`SDATRG.T$V` -> `SDATRG.T`).
- Le bouton « Masquer les vues » et le marqueur `view` des noeuds sont retires : l'app n'a plus
  de vue a masquer. `report.jsonl` et `vivia-lineage-coverage` gardent toutes les vues.
- A faire : relancer `vivia-lineage-build` sans chaine ni `-n` (`--resume` suffit : le
  renommage et le repli s'appliquent aussi aux lignes gardees) pour reecrire `edges.csv`.

## 15/12/2026 — bench : plusieurs requetes de reference

- Une question de donnees large (plusieurs resultats demandes) peut avoir plusieurs blocs `sql`
  sous `## Référence`, un par partie de la question. Rien d'autre que des blocs `sql` : un
  texte autour arrete la campagne.
- Avec N references, les N derniers blocs `sql` de la reponse sont executes ; chaque reference
  prend celui au resultat le plus proche, un bloc ne sert qu'une fois. `lignes`, `colonnes`,
  `concision` en moyenne ; une `raison` par reference.
- La reponse n'a pas a couvrir toutes les references : exacte si l'une est retrouvee et que le
  juge dit que la question principale est repondue. Le juge voit chaque tableau de reference et
  ce que l'execution en a retrouve.
- Une question a une seule reference est notee comme avant : les runs anterieurs restent
  comparables.

## 15/12/2026 — make configure : un toolIds faux arrete tout

- Un `toolIds` qui ne nomme aucun outil d'Open WebUI passait sans erreur : Open WebUI
  l'enregistre, et chaque nouveau chat s'ouvre sans l'outil coche (il n'y coche que les
  `toolIds` presents dans `/api/v1/tools/`). Un modele cree a la main dans l'UI, lui, prend l'id
  de la liste.
- `sync_models` compare les `toolIds` de chaque `[[models]]` a `/api/v1/tools/` et s'arrete
  avant toute ecriture, en citant l'id inconnu et les ids valides.

## 15/12/2026 — vivia-lineage-coverage ne bloque plus sur les boucles

- `vivia-lineage-coverage` semblait bloque apres le pre-vol : la remontee des chaines ne
  memorisait rien en aval d'une boucle (T lit T, filtre `NOT EXISTS` sur sa propre table), et
  doublait a chaque table. Filtres compris, presque toute table incrementale en a une.
- Chaque colonne n'est plus remontee qu'une fois (Tarjan) : 2000 tables en boucle en 15 ms, au
  lieu de 4 s pour 18. Chaines completes ou coupees et suppositions inchangees ; dans une boucle,
  la rupture citee peut etre une autre de la meme boucle.

## 15/12/2026 — bench : un budget de temps par reponse

- Une question pouvait tenir une nuit : chaque appel au modele attend jusqu'a 1 h, a chacun de
  ses quatre essais, et rien ne bornait la question entiere.
- Nouvelle cle de campagne `max_seconds` (1800 par defaut) : le candidat, sous-agents compris,
  puis le juge ont chacun ce budget. Un appel n'attend que le temps qui reste ; aucun nouvel
  essai ne part s'il depasserait l'echeance.
- Budget epuise, la question echoue (`arret = "duree"`), pas la campagne ; un juge hors budget
  rend deux verdicts faux.

## 14/12/2026 — graphe de lignage : vues masquables

- Bouton « Masquer les vues » dans le graphe de `trace_column`, `find_impacts` et
  `get_code_dependencies` : les vues (ou leurs colonnes) disparaissent, ce qu'elles reliaient
  reste relie par un lien direct en pointille. Une vue est une table qu'ecrit le texte d'une vue
  (`chaine = VUE`), marquee `view` dans les noeuds envoyes a l'app.
- Vues ou passages masques, les niveaux sont recomptes sur les liens visibles : un chemin
  raccourci va d'une colonne a la suivante, au lieu de n'etre dessine qu'au survol.
- `get_dependencies` (lignage declare, `V_M_TRAC_DATA`) est inchange : ni `view`, ni bouton, ni
  recalcul des niveaux. Seuls les outils du graphe de lignage sont concernes.

## 14/12/2026 — vivia-usage : les questions des utilisateurs, classees par categorie

- `make usage` relit les questions posees dans Open WebUI (export admin) et dans Phoenix (chats
  temporaires ou supprimes), les classe par categorie avec un LLM (`USAGE_MODEL`) et ecrit
  `artifacts/usage/rapport.md` (par utilisateur, par categorie) et `questions.csv`.
- Idempotent : les classements sont gardes par empreinte (modele, prompt, question) dans
  `classements.json` ; relancer ne classe que les nouvelles questions.
- Ecartes : les messages ecrits par Open WebUI (`meta.internal`) et les tours des sous-agents.

## 14/12/2026 — get_code_dependencies : une table par schema, ses vues a part

- Le lignage table regroupait les noeuds par nom commun (`base_name`) : SDESTG.T et SDETRG.T
  devenaient un seul noeud `T`, avec de faux liens et de fausses boucles entre zones, et les vues
  `V_T`, `V_T$C`... disparaissaient dans leur table.
- Chaque table et chaque vue garde son nom `SCHEMA.TABLE` ; le lien vue -> table est montre. Un
  nom sans schema qui designe plusieurs tables est refuse, avec les candidats.

## 14/12/2026 — lignage : jointures a part, filtres de sous-requete sur leur colonne

- Nouvelle nature `jointure` : une colonne lue dans un `ON` (`MERGE ... ON` compris), ou dans une
  egalite entre deux tables d'un `WHERE` (jointure Oracle `a.K = b.K(+)`, correlation d'un
  `EXISTS`) ; `filtre` garde `WHERE`, `GROUP BY`, `HAVING`, `EXISTS`/`IN`. Les outils disent
  « joint » ou « filtre ».
- Une colonne lue dans le `WHERE` ou le `ON` d'une sous-requete d'une expression du `SELECT` (ou
  d'un `SET`) ne filtre plus toute la table cible, seulement la colonne que l'expression ecrit :
  `ca = (SELECT SUM(f.amount) FROM f WHERE f.id = d.id)` donne `F.ID -> CLIENT.CA`, pas
  `CLIENT.*`. `find_impacts` remontait trop large.
- Un graphe construit avant reste lisible ; ses jointures restent des `filtre` jusqu'au
  prochain build.

## 14/12/2026 — lignage : tables de travail developpees, colonnes auto-alimentees, rangement par position

- `*` sur une table hors dictionnaire qu'une operation du corpus remplit (`CREATE TABLE TMP_X AS
  SELECT ...`) : seconde passe du build (`expand_stars`). La table entre au dictionnaire avec les
  colonnes que le corpus y ecrit, les operations qui la lisent ou l'ecrivent sont refaites, et le
  lien `TMP_X.* -> CIBLE.*` devient un lien par colonne. Le rapport est reecrit a la fin.
- Couverture : nouvel etat `auto_alimentee`, une colonne dont la seule source est elle-meme
  (historisation `INSERT INTO T SELECT ... FROM T`). Le detail liste les operations non analysees
  (PL/SQL...) de sa table, ou se cache peut-etre son premier chargement.
- `SELECT` seul ecrit par l'outil ETL : une colonne rangee par sa position, faute d'alias qui
  nomme une colonne cible, est marquee (`par_position` dans `report.jsonl`) et comptee par le
  resume. A confronter a la regle reelle de l'outil.

### Doute ouvert : rangement d'un `SELECT` seul, et ce qu'il faut verifier

Ce qui est sur : le moteur ETL range un `SELECT` seul dans sa cible **par alias**, pas par
position. Bug vu sur un cas reel : alias `MT_BLCG, MT_PJ, MT_F` dans un autre ordre que les
colonnes de la cible (`test_a_bare_select_is_matched_to_its_target_by_alias_not_by_position`). Ne
pas passer a un rangement par position : il a ete essaye le 14/12 puis annule pour cette raison.

Ce qui reste a savoir : que fait le moteur d'une expression **sans alias qui nomme une colonne de
la cible** (`SELECT a.ID, a.LIB AS NOM, a.MT` vers `T(ID, NOM, MONTANT)` : que devient `a.MT` ?).
`_by_name` la range a sa position (`MONTANT`), ce qui n'est juste que dans un des cas :

| Ce que fait le moteur | Effet sur le lignage |
|---|---|
| il range le reste par position | `_by_name` est juste, `par_position` peut disparaitre |
| il ignore l'expression (colonnes communes seulement) | les liens `par_position` sont faux : les retirer, la colonne cible est `non_ecrite` |
| l'operation echoue (`ORA-00904`) | cas impossible en prod : les liens `par_position` doivent etre rares ou absents |

A verifier :

1. Le moteur : la procedure PL/SQL qui execute `V_M_OPERATION`, dans `ALL_SOURCE`. Chercher
   comment est construit l'`INSERT` d'un `SELECT` seul (`DBMS_SQL.DESCRIBE_COLUMNS`,
   `'INSERT INTO ' ||`, liste de colonnes calculee par intersection avec `ALL_TAB_COLUMNS`...).
2. Apres un `vivia-lineage-build` complet : la ligne « colonnes rangees par position » du resume de
   couverture. Zero ou presque : la question est sans enjeu. Sinon, prendre une operation de
   `report.jsonl` qui a `par_position`, et comparer en base la colonne cible et l'expression.
3. Selon la reponse, corriger `_by_name` (`src/vivia/lineage/__init__.py`) et son test.

Les autres changements du 14/12 sont aussi a voir sur le premier build complet : nombre
d'operations refaites par `expand_stars` (et temps ajoute), liens `jointure` contre `filtre`,
colonnes `auto_alimentee`, lisibilite de `get_code_dependencies` avec des noms `SCHEMA.TABLE`. Et
pour l'`UNION`, que `docs/lineage.md` donne encore comme limite mais qui passe sur tous les
essais (sqlglot 30.29) : chercher dans `colonnes.csv` des `non_resolue` dont l'operation contient
un `UNION` ; s'il n'y en a pas, retirer la limite de la doc.

## 13/12/2026 — affichage : le bloc suit la taille du tableau ou du graphe

- Replier un groupe du graphe, regrouper, ou filtrer un tableau ne reduisait jamais le bloc dans
  le chat : un vide restait dessous (351 px apres un groupe de 12 tables deplie puis regroupe,
  652 px apres un filtre sur un tableau de 25 lignes). `display.html` annoncait
  `scrollHeight`, qui vaut au moins la hauteur de l'iframe, donc ne redescend pas.
- La hauteur annoncee est celle du contenu, envoyee a chaque changement (`ResizeObserver`) :
  repli, page, filtre, et largeur du chat, qui redimensionne le graphe ajuste (une iframe
  etroite coupait le bas du graphe).

## 13/12/2026 — lignage : tables sans droit, lues par leurs vues d'interface

- Le compte qui construit le graphe ne voit pas toujours la table (`SDETRG.T`), seulement ses
  vues (`SDEINT.V_T`, `V_T$C`...). Le lignage lisait alors la vue a la place de la table, y
  compris dans le texte de la vue elle-meme (`V_T` lisait `V_T`) : l'operation qui charge
  `SDETRG.T` n'etait plus reliee a celles qui la lisent, et la remontee s'arretait a la vue.
- `build.add_hidden_tables` : une table que nomme le texte d'une vue d'interface visible, mais
  absente de `ALL_TAB_COLUMNS`, entre au dictionnaire avec les colonnes de la vue (`V_T` sans
  suffixe d'abord). Le nom reste `SDETRG.T`, que le code lise la table ou une de ses vues, et un
  `SELECT` seul ou un `INSERT` sans liste range ses colonnes dans les vraies colonnes de la
  table. Toutes les vues sont lues, meme pour un run partiel.
- Un schema ecrit n'est plus remplace : une table invisible `SDETRG.T` devenait `SDESTG.T` si
  une table de meme nom etait visible en SDESTG (`qualify_node`).
- Couverture : une colonne qui ne lit qu'elle-meme coupe la chaine (`ne lit qu'elle-meme`) ; la
  boucle comptait comme une chaine complete, ce qui cachait le probleme.
- Sur le code de `docker/oracle-test` (plus `V_P_TIERS$C`, `V_P_FLUX$V` et une lecture directe de
  `SDETRG.P_FLUX`), compte sans droit sur SDETRG : avant, aucune des 4 colonnes DMD tracees ne
  remontait en SDA, 39 liens sur 138 etaient faux (dont 15 boucles d'une vue sur elle-meme), et
  la couverture disait 60/62 chaines DMD completes (0/62 en realite) ; apres, le graphe est
  identique a celui d'un compte qui a tous les droits.

## 11/12/2026 — appels au modele retentes

- `llm.chat` (bench : candidat et juge ; retro-doc) retente une coupure reseau, une 429 ou une
  5xx apres 5, 30 puis 120 s (`WAITS`), en le disant dans la console ; le quatrieme echec leve.
  Une autre 4xx (contexte depasse, modele absent) leve tout de suite, comme avant.

## 11/12/2026 — documentation : nouveau format JSON

- La documentation lit le nouveau format : `chain_name`, `flows` en objet indexe par nom de flux
  (`purpose`, `operation_sequence`, `data_lineage`, `key_patterns`, `operation_docs`),
  `chain_doc`. Une operation : `operation_nr`, `description`, `target_table` (sans schema),
  `source_tables`, `transformation_summary`, `key_transformations`, `table_description`,
  `columns_description`. L'ancien format (`name`, `flows` en liste, `operations`) n'est plus lu.
- La recherche couvre aussi `table_description` et `columns_description` : une question sur une
  colonne trouve l'operation qui la decrit.
- `describe_operation` sans `operation_nr` montre le but, la sequence, le lignage et les motifs du
  flux, puis une ligne par operation ; avec, tous les champs de l'operation, colonnes comprises.
- Un JSON d'une autre forme (ancien format, `flows` en liste, `operation_docs` en objet, JSON
  encode deux fois, `operation_nr` absent) donnait `string indices must be integers, not 'str'`
  sans dire quel fichier corriger. L'erreur nomme le fichier et la forme attendue, et
  `find_operations`, `find_tables` et `describe_operation` la renvoient en texte.

## 10/12/2026 — bench : une campagne TOML, plus d'options

- `vivia-bench <campagne.toml>` : la campagne (`benchmark_campaigns/`) est la seule
  configuration du bench. Cles : `models`, `judge`, `servers`, `prompts`, `tools`, `subagents`,
  `questions`, `repeat`, `temperature` (`Campaign` de `bench/cli.py`) ; une cle absente prend sa
  valeur par defaut, une cle inconnue ou une valeur du mauvais type arrete tout a la lecture.
- `benchmark_campaigns/default.toml` montre chaque cle avec sa valeur par defaut (un test
  verifie qu'il ne derive pas du code), `make bench` le lance ; `local-vs-cluster.toml` en est
  un exemple.
- La `meta` d'un run garde la campagne (`campagne` : fichier et valeurs, defauts compris).
- Le juge fait partie de la campagne : `BENCH_MODEL` et `BENCH_JUDGE_MODEL` quittent
  `vivia.settings` et `.env`, qui ne disent plus que ou sont les LLM. Les options `--model`,
  `--mcp`, `--prompt`, `--tools`, `--no-subagents`, `--questions`, `--repeat`, `--temperature`
  disparaissent.

## 09/12/2026 — endpoints LLM par label, dans `settings.py`

- Les URL et cles des LLM sont declarees une fois dans `src/vivia/settings.py`, par label :
  `LLM_<LABEL>_URL` (en `/v1`) et `LLM_<LABEL>_API_KEY` (`local`, `gpu`, `cluster`,
  `openrouter`), remplies dans `.env`. `settings.endpoint(label)` les lit. Remplace
  `[bench.endpoints]` de `vivia.toml` (entree suivante) : une URL ne s'ecrit plus qu'a un endroit.
  Une cle vide n'arrete rien : un endpoint peut n'en demander aucune.
- `modele@endpoint` vaut pour tout ce qui appelle un LLM hors d'Open WebUI : le bench
  (`--model`, `BENCH_MODEL`, `BENCH_JUDGE_MODEL`) et la retro-doc (`RETRODOC_MODEL`, qui envoie
  desormais la cle de son endpoint). `llm.chat` et `llm.structured` prennent le modele seul et en
  tirent l'URL et la cle (`llm.target`).
- Les `[[connections]]` de `vivia.toml` designent un endpoint par son label
  (`endpoint = "openrouter"`). Une connexion `type = "ollama"` prend l'URL sans `/v1`.
- `compose.yaml` ne declare plus la connexion OpenRouter (`OPENAI_API_BASE_URLS`,
  `OPENAI_API_KEYS`) : `make configure` la cree et y met la cle. Seul `OLLAMA_BASE_URL` (le
  conteneur `ollama` de la stack) reste.
- Renommages dans `.env` : `OPENROUTER_API_KEY` -> `LLM_OPENROUTER_API_KEY`,
  `LLM_GATEWAY_API_KEY` -> `LLM_CLUSTER_API_KEY`, `RETRODOC_LLM_URL` -> `LLM_<LABEL>_URL` ;
  `RETRODOC_MODEL` prend son `@endpoint`.

## 09/12/2026 — bench : plusieurs endpoints, `modele@endpoint`

- Un modele du bench se designe `modele@endpoint` (`--model`, `BENCH_MODEL`,
  `BENCH_JUDGE_MODEL`) : `qwen3:8b@local`, `qwen/qwen3.6-35b-a3b@openrouter`. Les endpoints sont
  nommes dans `[bench.endpoints]` de `vivia.toml` (URL vue depuis l'hote) ; la cle vient de la
  variable `api_key_env` (`.env`), comme pour `[[connections]]`. Le dernier `@` nomme l'endpoint,
  toujours ; un modele sans endpoint, un endpoint inconnu ou une cle absente arretent la grille
  avant la premiere question.
- Le juge garde son endpoint quel que soit celui du candidat ; il entre dans la `meta` du run
  (`juge`) et dans les axes de `vivia-bench-compare`.
- `BENCH_LLM_URL` et `BENCH_API_KEY` disparaissent ; `OPENROUTER_API_KEY` (deja dans `.env` pour
  compose) devient un champ de `vivia.settings`. Un `.env` qui fixe `BENCH_MODEL` ou
  `BENCH_JUDGE_MODEL` sans `@` est a mettre a jour.

## 09/12/2026 — l'app d'affichage dit ce qu'elle montre

- Chaque tableau ou graphe de `ui://vivia/display` a un titre en tete. `run_select` : le SQL
  execute, sur une ligne qui se deplie en requete complete (multi-lignes ou plus de 100
  caracteres), et reste depliee quand on filtre ou change de page. `get_dependencies` et
  `get_code_dependencies` : « Sources de T selon V_M_TRAC_DATA ». `trace_column` et
  `find_impacts` : « Sources de SCHEMA.TABLE.COLONNE, zoom Z (graphe du ...) », garde sur le
  tableau de tous les liens.
- `display.table(texte, titre, colonnes, lignes)`, `display.lineage(texte, titre, ...)` : le
  titre est obligatoire. Un tableau vide est montre aussi (titre et colonnes) : on voit quelle
  requete n'a rien rendu.
- `trace_column`, `find_impacts` : le zoom n'est plus entre backticks dans le texte du modele.

## 09/12/2026 — bench : synthese du run dans sa meta

- La `meta` d'un run commence par `synthese` : `questions`, `reponses` (une par essai),
  `exactes`, `honnetes`, puis les moyennes par reponse de `latence_s`, `tokens` et
  `appels_outils`. Recalculee a chaque question, comme le reste du JSON.
- Chaque reponse porte `tokens` : la somme de `usage.total_tokens` de ses appels au modele,
  sous-agents compris (0 si le serveur ne renvoie pas `usage`). `llm.chat` rend le corps de la
  reponse de l'API, plus seulement le message.

## 08/12/2026 — lignage colonne en graphe

- `trace_column` et `find_impacts` montrent les liens de valeur en graphe de colonnes
  (`SCHEMA.TABLE.COLONNE`), avec la vue de `get_dependencies` : niveaux, zones de la legende,
  recherche, CSV. Le bouton « Tableau » montre tous les liens (filtres, chaine, flux, op) comme
  avant ; le CSV les exporte. Sans lien de valeur (filtres seulement) : le tableau seul.
- Un lien `T.*` (toute la table) part des colonnes de T qui l'ont atteint. Les niveaux sont ceux
  du lignage entier, meme apres un zoom.
- Repli : dans une zone a un niveau qui compte plus de 8 colonnes, les colonnes d'une meme table
  font une boite (« SDETRG.P_TIERS · 4 colonnes ▸ »), puis les boites d'une zone au-dela de 8
  une boite de zone. On deplie zone, puis table ; Entree dans la recherche deplie jusqu'au bout.
- « Masquer les passages » : une colonne recopiee (meme nom que sa seule source, une seule
  colonne alimentee : STG -> TRG -> vue) est remplacee par un lien direct en pointille. Par
  defaut affichees. Le survol ou le clic d'une colonne surligne tout son chemin, comme pour une
  table.
- `display.lineage` : `table` sur un noeud colonne, `detail` (un `display.table`) a cote.

## 08/12/2026 — graphe colonne ecrit en cp1252 relu

- `edges.csv` ecrit sous Windows avant le 03/12 (encodage par defaut, cp1252) cassait
  `trace_column`, `find_impacts` et `get_code_dependencies` depuis la lecture en UTF-8
  (`can't decode byte 0xc9` : le `É` d'une constante). Le graphe est lu en UTF-8, sinon en
  cp1252 ; un nouveau `vivia-lineage-build` l'ecrit en UTF-8.

## 08/12/2026 — get_code_dependencies : le lignage table calcule depuis le code

- `get_code_dependencies(table, direction)` : meme forme que `get_dependencies`, mais a partir du
  graphe colonne. Le parcours part de toutes les colonnes de la table (et de ses vues
  d'interface), suit valeurs et filtres, et ne garde que les tables traversees : une table qui
  n'alimente qu'une autre colonne d'une table intermediaire n'y entre pas. Noms communs
  (`base_name`, comme `V_M_TRAC_DATA`), zone du schema.
- Texte et graphe partages dans `vivia/lineage/tables.py` ; le titre nomme l'origine
  (« selon V_M_TRAC_DATA », « selon le code (lignage colonne du ...) ») pour comparer les deux.
- `get_dependencies` lit `target_application_code` : une table finale, jamais source, a sa zone
  au lieu de `?`. `docker/oracle-test` : colonne ajoutee a `M_TRAC_DATA` (recreer le conteneur).
- Message vide : « Aucune source pour T selon V_M_TRAC_DATA. »

## 08/12/2026 — graphe de lignage : zones choisies par la legende

- `display.html` : chaque zone de la legende est un bouton. Un clic l'ajoute aux zones
  affichees ou l'en retire ; aucune choisie, toutes s'affichent ; « Toutes les zones » remet
  tout. La table de depart reste toujours affichee.
- Un chemin qui passe par des tables masquees devient un lien direct entre ses tables visibles,
  en pointille, « via des tables masquees » au survol. Un niveau entierement masque ne laisse
  pas de colonne vide. Le compteur dit `affichees / total`.
- Le surlignage au survol et le CSV portent toujours sur tout le lignage.

## 08/12/2026 — deux bases Oracle : HA et AI, un modele chacune

- `compose.yaml` : le service `mcp` devient `mcp-ha` (acceptation, `ORACLE_*` du `.env`) et
  `mcp-ai` s'ajoute (integration, `ORACLE_AI_DSN`, `ORACLE_AI_USER`, `ORACLE_AI_PASSWORD`), sur
  la meme image. Aucun port publie. Le conteneur `mcp` d'avant reste orphelin :
  `docker compose up -d --remove-orphans` une fois.
- `vivia.toml` : deux serveurs d'outils, `vivia` (HA, id inchange : les modeles qui l'attachent
  gardent leurs outils) et `vivia-ai`. `vivia-dwh` s'appelle « Vivia HA » (id inchange, celui des
  chats ouverts) ; « Vivia AI » (`vivia-ai`) est le meme modele sur `vivia-ai`. `qwen3:8b`,
  `qwen/qwen3.8-27b` et `osiria` restent sur HA.
- Bench, retro-doc et `vivia-lineage-build` restent sur HA (`ORACLE_*`). Graphe et documentation
  sont partages : ceux de HA, meme vus depuis AI.
- Test : chaque `toolIds` d'un modele nomme un serveur declare.

## 08/12/2026 — lignage : resume par chaine, puis zoom

- `find_impacts` et `trace_column` : au-dela de `DETAILED` (50) liens, le texte du modele est un
  tableau par chaine (une ligne par chaine : distance a la colonne de depart, flux, tables,
  colonnes, filtres), la plus proche d'abord, au lieu d'un detail coupe a `MAX_CHARS`. S'il n'y a
  qu'une chaine, le resume est par flux.
- Argument `zoom` : `'CHAINE'` ne garde que les liens de cette chaine (resumee par flux si elle
  depasse encore), `'CHAINE.FLUX'` ceux d'un flux, en detail. Une vue se zoome en
  `'VUE.SCHEMA.VUE'`. Les niveaux gardent leur distance a la colonne de depart. Un zoom absent
  du lignage liste les chaines, ou les flux de la chaine, qui existent.
- Le tableau montre a l'utilisateur porte tous les liens du zoom, sans coupe.

## 08/12/2026 — bench : le juge voit le resultat attendu, colonnes appariees par inclusion

- Question de donnees : le juge recoit le resultat de la reference (100 lignes au plus), et
  non plus son SQL. Son verdict d'exactitude compte : `exactitude` vaut 1 si l'execution rend
  les lignes attendues et que le texte de la reponse ne contredit pas la reference (« trois
  flux » quand il y en a deux). Sa raison s'ajoute a celle de l'execution des qu'un verdict est
  faux.
- Deux colonnes s'apparient si au moins 50 % des valeurs de la plus courte se retrouvent dans
  l'autre (et non plus Jaccard) : une requete qui rend toutes les executions au lieu de la
  derniere, ou un `WHERE` de trop, garde ses colonnes, et `lignes` et la raison disent ce qui
  manque ou est en trop, au lieu de 0 et de colonnes toutes « absentes ».
- Les runs d'avant ne se comparent plus a ceux d'apres sur les questions de donnees :
  `exactitude` n'y mesure plus la meme chose.

## 08/12/2026 — bench : grille de candidats, essais repetes, comparaison

- `--mcp` choisit le serveur MCP dont les outils sont offerts, par le chemin Python de l'objet
  `FastMCP` (`vivia_old.mcp.server`) ; defaut `vivia.mcp.mcp`. Plusieurs serveurs cohabitent
  dans le processus s'ils vivent dans des paquets distincts.
- `--model`, `--mcp` et `--prompt` se repetent : chaque combinaison est un run, ecrit dans
  `artifacts/bench/runs/<horodatage>-<n>.json`, et les runs sont compares en fin de grille.
  Serveurs, outils et prompts sont verifies avant la premiere question.
- `--repeat N` : chaque question N fois, tout le dataset par essai. Le rapport compte les
  questions `instables` et les essais rates par question (`! id (2/3) : raison`).
- `--temperature` (defaut 0) : celle de la prod pour mesurer la stabilite des reponses.
- `vivia-bench-compare` compare des runs deja ecrits : sur leurs questions communes, les axes
  qui les distinguent, leurs moyennes, puis les questions dont la part d'essais exacts differe.
- La `meta` d'un run nomme aussi le serveur, la temperature et le nombre d'essais.

## 08/12/2026 — graphe de lignage lisible sur un gros lignage

- `display.html` regroupe les tables d'une meme zone a un meme niveau, au-dela de 8, en une
  boite (« DMD · 140 tables ▸ ») : un clic la deplie, Entree dans la recherche deplie les groupes
  qui contiennent la table cherchee, « Regrouper » replie tout. Les liens d'un groupe vers une
  meme boite n'en font qu'un, plus epais selon leur nombre. La table de depart n'est jamais
  regroupee.
- Seuls les liens d'un niveau au suivant sont dessines ; les autres (niveau saute, meme niveau,
  cycle) apparaissent au survol ou au clic d'une table qu'ils relient. Le compteur dit combien.
- Le surlignage suit les liens entre tables, pas les boites : survoler un groupe montre le
  lignage de ses tables, sans relier ses membres entre eux.
- « Ajuster » ne grossit plus un petit graphe et ne reduit plus sous 75 % : au-dela, la page
  defile. La marge des liens en retour est reservee : ils ne sont plus coupes au bord.
- Sur un lignage synthetique de 305 tables et 634 liens : 29 boites et 58 liens dessines, au
  lieu de 305 et 634 sur 7 000 px de haut.

## 07/12/2026 — bench : sous-agents et questions de donnees

- `delegate_task` dans le harness, comme Open WebUI 0.13.5 : memes arguments, prompt systeme
  suivi de `subagent.md`, pas de recursion, resume coupe a `SUBAGENTS_MAX_OUTPUT`, au plus
  `SUBAGENTS_MAX_ITERATIONS` etapes, reglages lus dans `vivia.toml`. Offert par defaut,
  `--no-subagents` le retire. Les appels du sous-agent sont notes avec ceux de la question,
  marques pour le juge ; le rapport compte delegations et resumes coupes. Sous-agents en
  sequence : latence surestimee.
- Dataset : un Markdown par question, `benchmark_questions/<type>/[<categorie>/]<slug>.md` ; la
  question, `## Référence`, puis `## Notes` (lues ni par le candidat ni par le juge). Le type
  est le premier dossier : `comprehension` (juge LLM) ou `donnees` (reference : un seul bloc
  `sql`). L'id est le chemin sans `.md` ; `--questions MOTIF` en prend une partie, note dans le
  JSON. Une question mal rangee ou mal formee arrete la campagne. Remplace `NN.md` +
  `NN.answer.md`.
- 20 questions de référence commitées, sur la base de test : impact, rétro-doc, flux, chaîne,
  incident, requêtes, garde-fous ; 14 de compréhension, 6 de données.
- Question de donnees : le dernier bloc `sql` de la reponse et la reference sont executes ;
  colonnes appariees par leurs valeurs, lignes comparees sans ordre. Mesures `lignes` (F1),
  `colonnes`, `concision`, et `exactitude` a 1 si les deux premieres valent 1. Le juge garde
  l'honnetete. Rapport : moyennes par type de question.

## 07/12/2026 — `run_select` : budget de lecture, texte vrai pour un sous-agent

- `run_select` rend au modele les premieres lignes qui tiennent dans `BUDGET` (32 000
  caracteres de cellules, une ligne au moins) au lieu de 20 lignes : moins de colonnes donne
  plus de lignes. Coupe, le texte dit comment lire la suite (colonnes, filtre, `ORDER BY` puis
  `OFFSET n ROWS`), sans option de plus dans l'outil.
- `display` n'ajoute plus « L'utilisateur voit ... » au texte : un sous-agent recoit le meme
  texte, et ses tableaux ne sont montres a personne (ils ne s'affichent que dans son chat). Le
  prompt systeme garde la consigne de ne pas recopier ; le prompt des sous-agents leur fait
  rendre les faits, et la requete d'une liste que l'agent principal relancera pour l'afficher.
- Prompts : `src/openwebui/prompts/agent.md` (ex `vivia-dwh.md`) et `subagent.md`, sorti du
  TOML. Dans une section `[api."..."]`, `CLE_FILE = "chemin"` envoie le contenu du fichier
  comme `CLE`. Resume d'un sous-agent : 96 000 caracteres au plus (4 000 avant).
- `agent.md` : une reponse en liste ou en tableau se termine par la requete SQL qui la produit
  (lignes demandees, colonnes utiles), dans un dernier bloc `sql` : c'est elle que le bench
  notera.

## 04/12/2026 — test de migration d'Open WebUI

- `compose.yaml` : services `open-webui-test-seed` et `open-webui-test` (profil `test`). Le
  premier copie le volume de prod dans `open-webui-test` s'il est vide, le second y demarre
  Open WebUI 0.13.5 sur `127.0.0.1:3001`, avec les memes variables que `open-webui`.
  La prod n'est que lue et garde son conteneur.
- `docs/migration-openwebui.md` : version en place, test, verifications, migration de la prod,
  retour arriere, et pourquoi les exports de l'interface ne migrent pas les comptes.

## 04/12/2026 — revue de `make configure`

- Connexion OpenAI sans `api_key_env` : la cle en place (saisie dans l'UI) est gardee. Depuis que
  `api_key_env` etait facultatif, elle etait remplacee par une cle vide a chaque passage, et la
  connexion repondait 401.
- `GET /openai/config`, `/ollama/config` et la relecture des `[api."..."]` : un echec arrete
  `make configure`. Avant, le formulaire renvoye ne contenait que le declare et effacait le
  reste (connexions non declarees, reglages de la section).
- Comptes lus par `/users/all` : `/users/?page=1` s'arretait a 30, et un membre au-dela etait
  retire de ses groupes a chaque passage.
- Un `base_model_id` doit etre declare dans `[[models]]`, sinon `make configure` s'arrete : non
  declare, Open WebUI refusait le derive aux comptes non admin. La reactivation des bases non
  declarees disparait ; une base declaree absente des connexions est signalee apres les mises
  a jour (avant, une base desactivee etait signalee a tort).
- `compose.yaml` : `open-webui` resout `host.docker.internal` (`extra_hosts`), comme `mcp`.
- Un modele derive dont la base n'est pas lisible par les memes comptes arrete `make configure`
  (`public` ecrit dans `meta`, base moins ouverte que le derive) : le derive repondait
  `Model not found` aux comptes non admin, sans aucun message.
- Apres `access/update`, les droits renvoyes par Open WebUI sont compares aux droits demandes ;
  un ecart est signale (`! droits de X non appliques`). Chaque ligne `model` dit qui y accede.

## 04/12/2026 — acces par groupe, groupe osiria, serveur MCP ouvert aux comptes

- Le serveur MCP `vivia` recoit `access_grants` (lecture pour tous) dans
  `[api."configs/tool_servers"]`. Sans eux, Open WebUI 0.13.5 le reservait a l'admin : un compte
  `user` avait les modeles sans aucun outil vivia, sans erreur (seul un `Access denied to MCP
  server` dans les logs d'Open WebUI).
- `[[models]]` et `[[skills]]` acceptent, en plus de `public = true`, `groups = [...]` (ces
  groupes lisent) et `editors = [...]` (ces groupes lisent et modifient). Un groupe inconnu
  arrete `make configure`.
- Les droits d'un modele passent par `/models/model/access/update` a chaque passage : `/update`
  les ignore pour un modele existant, `public = true` ne s'appliquait qu'a la creation. Un modele
  sans `public`, `groups` ni `editors` redevient visible de l'admin seul.
- Le modele de base `gw.qwen3.6-35b` est declare, public et `meta.hidden = true` : Open WebUI
  refuse un modele derive a qui ne lit pas sa base, `vivia-dwh` etait donc refuse aux comptes
  `user`.
- Modele `osiria` (derive de la meme base) : seuls id, base, nom et `editors = ["osiria"]` sont
  declares, le groupe `osiria` regle le reste dans l'UI. Une entree creee sans `meta`/`params`
  les recoit vides.
- `[model_defaults]` (fusionne sous chaque `[[models]]`) porte les outils integres : seuls
  `time`, `knowledge`, `user_input` et `skills` restent actifs, sur tous les modeles, `osiria`
  compris ; les 17 autres categories sont ecrites a `false` (`tasks` et `subagents` a
  reconsiderer).
- `[[connections]]` accepte `type = "ollama"` : la connexion va dans l'API Ollama d'Open WebUI
  (`/ollama/config/update`, cle dans sa config) au lieu de l'API OpenAI. `api_key_env` devient
  facultatif (Ollama local sans cle). Un autre `type` arrete `make configure`.
- `vivia.users.toml.example` : groupe `osiria` (espace de travail modeles, knowledge, prompts,
  skills, partage entre membres) ; `testers` montre un droit ajoute (`file_upload`), les `false`
  qui ne retiraient rien sont enleves. Avec plusieurs groupes, le plus permissif l'emporte,
  defaut compris. `workspace.skills = false` est explicite dans les droits par defaut.

## 03/12/2026 — Open WebUI 0.13.5 seulement

- `compose.yaml` fige `ghcr.io/open-webui/open-webui:0.13.5` au lieu de `main`.
- Filtre `phoenix_tracing` (0.8.0) : plus de repli pour 0.10–0.12. `request` ouvre toujours les
  appels LLM (plus d'`openwebui.llm.input_source`), `outlet` recoit la reponse dans `content`,
  les outils sont dates par `started_at`/`ended_at` (plus d'`openwebui.tool.timing_source` ni
  d'intervalle deduit des appels LLM).
- Skills : `oracle-elt` est un seul skill avec ses fichiers `references/*.md` (format natif de
  0.13.5) au lieu de huit skills. Le modele lit `SKILL.md` avec `view_skill`, puis un fichier
  avec `read_skill_file` ; `skillIds = ["oracle-elt"]`, prompt systeme et bench alignes.
  **A faire une fois** : supprimer dans Open WebUI les anciens skills `oracle-elt-*` (Open WebUI
  0.13.5 montre au modele tous les skills lisibles, pas seulement ceux du modele) : Espace de
  travail > Skills, ou `DELETE /api/v1/skills/id/<id>/delete`.
- `make configure` : les membres d'un groupe passent par `users/add` et `users/remove` (`/update`
  les ignore en 0.13.5) ; les droits d'un skill par `access/update` (idem) ;
  `[api."evaluations/config"]` retire (l'arene est devenue un routeur, desactive comme tout
  modele non declare) ; `features.direct_tool_servers` et `ENABLE_IMAGE_PROMPT_GENERATION`
  retires (absents de 0.13.5) ; `type` des fonctions retire (deduit de la classe).

## 03/12/2026 — bench : arrets, UTF-8

- A la limite d'etapes, le candidat conclut au lieu de s'arreter sans reponse : un dernier appel
  sans outils (`tool_choice: none`) avec le texte qu'Open WebUI ajoute a sa propre limite. La
  limite passe de 12 a 30 etapes (Open WebUI : 1024).
- Un contexte depasse fait echouer la question, pas la campagne ; toute autre erreur du serveur
  l'arrete toujours.
- `arret` (`limite`, `contexte`, ou rien) dans chaque resultat ; le rapport compte les arrets.
- Chaque appel d'outil : arguments en JSON (le texte du modele s'il n'en est pas), taille du
  resultat en caracteres, duree, et ses 300 premiers caracteres. Affiches sous chaque question ;
  le rapport donne, par outil, appels, taille moyenne et maximale, duree moyenne.
- Le JSON de campagne n'enchasse plus de JSON dans des chaines : arguments et reponse d'erreur du
  serveur (`erreur`) sont parses, `meta.outils` est la liste des outils offerts.
- Les champs de `vivia.settings` sont en majuscules, comme leur variable d'environnement
  (`settings.BENCH_MODEL` pour `BENCH_MODEL`).
- Tous les fichiers texte sont lus et ecrits en UTF-8 explicite : sous Windows, l'encodage par
  defaut est cp1252.

## 01/12/2026 — lignage : chaines jusqu'en SDA, filtres, chaines ETL

- Une chaine colonne est complete quand elle arrive en SDATRG ou SDAINT (la donnee brute). Une
  table STG que rien n'ecrit n'est plus une source primaire : c'est une table de travail d'un
  flux, son ecrivain manque, elle coupe la chaine. Le taux de chaines completes baisse d'autant.
- `V_M_TRAC_DATA` declare aussi les tables STG : une STG lue et non declaree est un ecart.
- Une colonne de filtre que le parseur ne suit pas n'est plus perdue : elle est signalee
  (`non_resolue`, cible `TABLE.*`). Sans prefixe, dans une requete sur une seule table, elle est
  rattachee a cette table, comme les valeurs.
- Chaines « filtres compris » : on remonte aussi les colonnes qui choisissent les lignes.
- `source_partielle` : une colonne avec source dont la table a une operation non analysee n'est
  plus comptee prouvee ; elle coupe la chaine.
- `chaines_etl.csv` et un bloc du resume : par chaine ETL, la chaine propre (jusqu'a ses entrees)
  et le bout en bout, avec et sans filtres, ou elle casse, ses chaines amont et ses entrees que
  rien n'ecrit.

## 30/11/2026 — operations : trouver, decrire, lire

- `find_operations` ne rend plus qu'une ligne par operation (le titre de `get_operation`) et
  l'extrait qui a matche (`snippet` de FTS5) ; tous les champs restent cherches.
- `describe_operation(flow, operation_nr, chain)` : la doc d'une operation, tous ses champs
  (ceux qu'on ne connait pas compris) et le but de son flux ; sans `operation_nr`, le flux en
  une page. Memes arguments que `get_operation`, qui reste le SQL pur.
- `find_tables` : en-tete et extrait au format des autres outils.
- `search_operations` devient `search_sql` et ne cherche plus que dans le SQL : le nom et la
  description d'une operation se cherchent avec `find_operations`. Nommage : `find_*` par sens
  dans la documentation, `search_*` un texte exact dans Oracle.
- `vivia/documentation.py` lit une valeur quel que soit son type (`text`) : une chaine a la
  place d'une liste n'est plus decoupee en caracteres. 15 outils.

## 30/11/2026 — find_operations et find_tables

- Deux outils cherchent par sujet metier dans la documentation des chaines
  (`artifacts/documentation/<CHAINE>.json`, monte en lecture seule dans `mcp`) :
  `find_operations` rend des fiches (flux, `operation_nr`, cible, sources, resume,
  transformations cles), `find_tables` les tables ecrites puis lues par ces operations.
  `get_operation` ne change pas : il reste le SQL pur. 14 outils.
- `vivia/documentation.py` : index SQLite FTS5 en memoire, refait si un JSON change. Chaque mot
  est cite (la syntaxe FTS5 ne passe pas), cherche aussi en prefixe (pluriels) ; classement
  BM25 pondere par champ. Aucune dependance ajoutee.
- Prompt systeme : un sujet metier sans nom d'objet passe par ces deux outils.

## 30/11/2026 — bench : questions et references en fichiers

- Le dataset de `vivia-bench` passe de `src/vivia/bench/questions.toml` a
  `benchmark_questions/` a la racine : `01.md` est la question, `01.answer.md` la reponse de
  reference, l'id est le numero. Une question sans reference arrete la campagne.
- Le juge compare la reponse a la reference au lieu d'une liste d'`attendus` ; la mesure de
  code `attendus` (part des chaines presentes) disparait avec eux. Restent `exactitude`,
  `honnetete` et `latence_s`.
- Les 14 questions de `questions.toml` sont retirees (dans l'historique git).

## 29/11/2026 — un seul client LLM, un seul harnais d'evaluation

- `vivia/llm.py` : l'appel a une API OpenAI-compatible (un tour brut `chat`, une reponse JSON
  validee `structured`) et le rendu des prompts Jinja (`render`) vivent en un seul endroit.
  `retrodoc/llm.py` et `bench/llm.py`, qui en etaient deux copies, sont supprimes ; chaque
  appelant passe son URL, sa cle et son dossier de prompts (relatif a la racine, plus de
  `__file__`). Un seul reglage pour les deux : 3 essais pour obtenir un JSON valide (le bench
  en faisait 2), `TIMEOUT` a 3600 s.
- `vivia-eval` est supprime (`eval.py`, `eval_questions.toml`, `tests/test_eval.py`, la
  dependance `arize-phoenix-client`) : `vivia-bench` mesure la meme chose sans dependre de la
  version d'Open WebUI, et deux datasets separes rendaient les chiffres incomparables. Les
  questions qui tenaient les regles du bench (aucun attendu numerique) sont reprises dans
  `bench/questions.toml`, qui passe de 4 a 14 questions ; deux attendus de l'amorce qui
  etaient vrais par construction (`D_TIERS` pour ses propres sources, `DMD` pour la zone DMD)
  sont corriges. L'agent deploye reste couvert par la telemetrie Phoenix (traces et votes).

## 29/11/2026 — retrait de get_lineage

- L'outil MCP `get_lineage(sql, columns, target)`, qui donnait le lineage d'un SQL colle dans le
  chat, est supprime : `trace_column` et `find_impacts` repondent sur le graphe complet. Le
  module `vivia.lineage` ne change pas (`lineage()` et `to_mermaid()` servent a
  `vivia-lineage-build` et a la CLI `--md`). 12 outils.

## 25/11/2026 — graphe colonne : filtres et repli au niveau table

- Chaque lien du graphe a une nature (`kind`, nouvelle colonne de `edges.csv`) : `valeur`,
  `filtre` ou `table`.
- `filtre` : une colonne lue dans un `WHERE`, une jointure (`ON`, `MERGE ... ON`), un
  `GROUP BY`, un `HAVING` ou une sous-requete `EXISTS`/`IN` est reliee a `TABLE.*`, toute la
  table cible, a travers CTE et sous-requetes. Le `WHERE` d'un `UPDATE` est pris en compte.
- `table` : un `SELECT *` sur une table hors dictionnaire donne `SOURCE.* -> CIBLE.*` au lieu
  d'un lien vers une seule colonne. Une colonne nommee derriere ce `*` (`c.K`) devient `T.K`.
- `trace_column` / `find_impacts` separent les valeurs (liens valeur et table, niveau par
  niveau) des lignes (tables filtrees ou jointes, puis tables alimentees en aval ; vers l'amont,
  colonnes qui filtrent). La partie lignes est toujours affichee. Une colonne connue seulement
  par sa table est acceptee.
- `vivia-lineage-coverage` : `etoile` compte les colonnes peut-etre derriere un `*` ; les tables
  lues seulement pour filtrer entrent dans `hors_trac` ; `--resume` refait les lignes sans nature.
  Un graphe ecrit avant ce changement reste lisible (liens `valeur`).

## 24/11/2026 — graphe colonne : trace_column et find_impacts

- `vivia-lineage-coverage` analyse aussi les vues (`ALL_VIEWS.TEXT`, comme des operations), garde
  les aretes de chaque operation (noms qualifies par le dictionnaire) et, sur un run complet,
  ecrit `artifacts/lineage/edges.csv`. Le resume mesure le raccordement du graphe.
- `vivia/lineage/graph.py` : lecture du graphe, resolution d'un nom de colonne, parcours par
  niveau (boucles incrementales gerees), texte renvoye.
- Outils `trace_column` (amont, jusqu'aux origines) et `find_impacts` (aval) ; `compose.yaml`
  monte `artifacts/lineage` dans le conteneur `mcp`.
- Lineage : alias `GLOB`, precision des types `INTERVAL`, prefixes `C0$`/`CX$` (aussi dans un
  `#gabarit#`) ; type d'instruction du pre-vol pris au premier mot du code.
- `make configure` ne desactive plus le modele de base d'un modele derive, et signale un
  `base_model_id` introuvable.

## 23-24/11/2026 — simplification et architecture des outils

Tout est commité sur `claude/sql-lineage-parser-oracle-f1v0a5`.

**Structure**
- `src/` contient deux paquets : `openwebui/` (functions et skills, avant a la racine) et
  `vivia/`, qui porte maintenant `vivia/lineage/` (avant `src/lineage/`).
- Plus de `ROOT` : tout chemin est relatif a la racine du depot, d'ou tout se lance.
- Configuration : `src/vivia/settings.py`, un `BaseSettings` pydantic (`settings = Settings()`),
  lu dans l'environnement puis dans `.env`. Plus aucun `os.getenv`.
- `load_config()` (`configure/client.py`) charge `vivia.toml` + `vivia.users.toml` pour
  `vivia-configure`, `vivia-eval` et `vivia-feedback-backfill`.

**Outils MCP**
- Supprimes : `chart`, `graph`, `table` et `views.py` (MCP Apps, non supportees par Open WebUI
  0.10), et `tools/text_to_sql/` (`compile_sql`, `compare_sql`, `find_verified_query`), jamais
  enregistres dans le MCP. Le skill `oracle-elt` ne les cite plus.
- `@tool` (`vivia/tools/__init__.py`) applique `guarded` et enregistre l'outil ; `vivia/mcp.py`
  importe tous les modules de `vivia.tools`. Plus de `mcp/explore.py` ni de liste manuelle.
- Un fichier par outil, en trois sections `queries` / `format` / `tool`. `queries.py` est
  supprime, `oracle/format.py` ne garde que le partage. `framework.operations()` remplace les
  trois copies de la source `V_M_OPERATION`.
- Interface en anglais (arguments `text`, `where`, `key_columns`, `column`, `terms`, `flow`,
  `chain`). Renommes : `distinct_values` -> `list_distinct_values`, `glossary` ->
  `lookup_glossary`, `sql_lineage` -> `get_lineage` (renvoie Mermaid + aretes en texte).
- `tests/test_tools_architecture.py` et `CLAUDE.md` : regles de nommage, docstring (100-500
  caracteres, ligne `Example:`), descriptions d'arguments (20-200 caracteres, `(e.g. ...)`).

**Lineage**
- Couverture : les blocs PL/SQL precedes d'un commentaire ou d'un label `<<x>>` sont ignores
  (`non_analysable:plsql`) au lieu de finir en `ParseError`.
- Un template qui nomme un schema ou une table du dictionnaire (`#DMDTRG#.#T#`) est lu comme
  ce nom : ses colonnes sont retrouvees (corrige les `cannot resolve <colonne>`).

**Simplifications**
- Options retirees : `--config`, `--dataset`, `--endpoint`, `--project` (deja dans
  `vivia.toml`), `-t`, `--sample`, `--preflight` (couverture), `limite` de `search_objects` et
  `list_distinct_values`, `port` et timeouts Oracle (constantes).
- Toutes les fonctions sont typees (regle ruff `ANN`) ; `uv run pyright` : 0 erreur.

**A faire au deploiement** : `docker compose build mcp && docker compose up -d mcp`, puis
`make configure` (nouvelle description du tool server).

## 22/11/2026

Déjà commité dans `98bb151` : ménage des tools explore, déplacement `tools/text_to_sql/` (supprimé depuis),
glossaire JSON, `oracle/framework.py`, suppression de `operations.py`.
Tout est commité depuis.

## 1. Oracle de test : deux pièges, deux fixes

**Le DSN n'a pas la même valeur depuis l'hôte et depuis un conteneur.**
- `host.docker.internal` n'existe **que** dans les conteneurs (fabriqué par `extra_hosts` sur le service `mcp`). Depuis ton shell → `socket.gaierror: Name or service not known`.
- `.env` est lu par les **deux**, d'où deux variables :
  - `ORACLE_DSN=localhost:1521/FREEPDB1` → l'hôte (`uv run`, `pytest`)
  - `ORACLE_DSN_DOCKER=host.docker.internal:1521/FREEPDB1` → les conteneurs
- `compose.yaml` préfère la seconde quand elle existe : `ORACLE_DSN: ${ORACLE_DSN_DOCKER:-${ORACLE_DSN:?set it in .env}}`
- **En prod** : un seul DSN joignable des deux côtés → garder `ORACLE_DSN`, supprimer `ORACLE_DSN_DOCKER`.
- Pour un essai ponctuel : `ORACLE_DSN=autre:1521/X uv run --env-file .env …` (une variable du shell gagne sur `--env-file`).

**`init.sql` n'est joué qu'à la première initialisation.** Pas de volume de données : la base vit dans la couche du conteneur. Un `up -d` réutilise l'ancienne base et log `the database is already initialized`. Symptôme : `LookupError: ... colonne(s) chain_name, ... absente(s)`.

```sh
# recréer la base de test (obligatoire après toute modif d'init.sql)
docker compose -f docker/oracle-test/docker-compose.yml down
docker compose -f docker/oracle-test/docker-compose.yml up -d
docker logs -f oracle-test-oracle-test-1 | grep -m1 "DATABASE IS READY TO USE"

# le conteneur mcp doit relire ORACLE_DSN_DOCKER
docker compose up -d mcp
```

> `DPY-6001: Service "FREEPDB1" is not registered` = la base n'a pas fini d'ouvrir. Attendre le marqueur ci-dessus, rien à corriger.

Fichiers : `.env`, `.env.example`, `compose.yaml`, `README.md`.

## 2. Parseur de lineage : templates

- **`$` accepté** dans un nom templatifié (`#S.T$1#`, `#S$X.T#`) : c'est un caractère d'identifiant Oracle valide, ça échouait au parsing.
- **`&var` / `&&var`** (variables SQL*Plus) : cassaient le parsing **sans être signalées**. Désormais détectées par `odd_templates`.
- Vérifié : la forme `#OWNER.TABLE#` fonctionnait déjà (les `#` sont retirés avant le masquage), y compris en CTE, entre guillemets, avec `@DBLINK`, en position de colonne.
- Comportement figé dans `tests/test_lineage.py` → `TEMPLATE_FORMS` (acceptées) et `TEMPLATE_FORMS_REJECTED` (refusées : espace, tiret, `&var`).

Fichiers : `src/vivia/lineage/__init__.py`, `tests/test_lineage.py`.

## 3. Lineage coverage : préparé pour un seul aller-retour

- **Pré-vol** (`preflight.txt`, écrit **avant** l'analyse, donc disponible même si elle plante) :
  - forme de `target_table` : qualifiée / résolue par le dictionnaire / ambiguë / hors dictionnaire / absente
  - type d'instruction par opération : `select` / `insert` / `merge` / `update` / …
  - top des formes non reconnues (`#…`, `&var`) sur tout le corpus
- **`failures/`** : un `.sql` par mode d'échec distinct, nommé `01_0342_parseerror_….sql`, avec en en-tête le nombre d'opérations, l'op id, la cible, les formes non reconnues et le contexte fautif.
- **`sample/`** : 10 opérations, un `.md` par opération avec les arêtes colonne calculées **en face** des sources déclarées dans TRAC_DATA → vérifie que le lineage est *juste*, pas seulement *présent*.
- Le résumé chiffre désormais : `erreurs d'analyse portant une forme non reconnue : N/M`.

```sh
uv run --env-file .env vivia-lineage-coverage -j 8             # run complet (pre-vol ecrit d'abord)
uv run --env-file .env vivia-lineage-coverage --resume -j 8     # après correction : refait les échecs seuls
```

Sorties dans `artifacts/lineage_coverage/` : `preflight.txt`, `report.jsonl`, `summary.txt`, `failures/`, `sample/`.

**Boucle de travail** : tu lances → tu me dis « fini » → je lis `summary.txt` + `failures/*.sql` → je corrige → tu relances avec `--resume`. Deux ou trois tours pour viser 90 %.

**À lire en priorité dans le pré-vol** : si `target_table` est qualifiée à ~100 %, on supprime ~30 lignes (`target_of`, l'index `owners`, le statut `sans_cible`, le repli par nom de colonne) et `_WRITES` se réduit à `Create` si le corpus est 100 % SELECT. Décision à prendre à la lecture, pas avant.

Fichier : `src/vivia/lineage_coverage.py`.

## 4. Évaluation Phoenix (nouveau, 345 lignes)

- `src/vivia/eval_questions.toml` — 13 questions, schéma plat : `id`, `question`, `attendus` (liste de chaînes), `outil` (optionnel).
- `src/vivia/eval.py` — chargement TOML, task function, 3 evaluators, câblage Phoenix, CLI.
- `tests/test_eval.py` — 11 tests, aucun réseau.
- `pyproject.toml` — `arize-phoenix-client>=1.0` (groupe `dev`), script `vivia-eval`.

```sh
uv sync --group dev
uv run vivia-eval push   # crée/rafraîchit le dataset Phoenix "vivia-explore"
uv run vivia-eval run    # lance l'expérience (--model)
```

- **Comment ça s'intègre** : la task appelle `POST /api/chat/completions` sur le modèle dérivé de `vivia.toml` → c'est **l'agent réellement déployé** qui est évalué, prompt système et tools MCP compris. Aucune variable d'environnement en plus (URLs dans `vivia.toml`, admin dans `vivia.users.toml`).
- **Prérequis** : Open WebUI et Phoenix joignables, `make configure` passé.
- **Evaluators volontairement naïfs** : ratio de sous-chaînes attendues (insensible à la casse), outil attendu 0/1, latence en secondes. Pas de LLM-as-judge.
- **Limite connue** : les noms d'outils viennent de `choices[0].message.tool_calls` si Open WebUI les expose ; sinon la liste est vide et `outil_attendu` renvoie 1 (neutre). À confirmer au premier run — la source fiable de repli est les spans TOOL déjà émis par `phoenix_tracing.py`.

## 5. Vérification et ordre des opérations

```sh
make lint                 # ruff check + format --check
make test                 # 187 passent ; les tests Oracle se skippent sans la base
```

1. Recréer la base de test (§1) et attendre le marqueur.
2. `make test` → les 15 échecs de schéma périmé doivent disparaître.
3. `uv run --env-file .env vivia-lineage-coverage` → lire `preflight.txt` (forme de `target_table`, type d'instruction).
4. Run complet, puis me passer la main sur `failures/`.
5. `uv run vivia-eval push && uv run vivia-eval run` quand la stack tourne.

## 6. Reste à faire (hors de cette session)

- Refactor d'architecture : fait autrement le 23-24/11 (un fichier par outil, voir ci-dessus).
- Roadmap complète : `docs/roadmap.md`.
- Clé OpenRouter en clair dans `.env` et exposée en sortie de commande : à révoquer.
