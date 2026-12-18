# vivia

Stack LLM locale : Ollama + Open WebUI 0.13.5 + serveur MCP + Arize Phoenix. La version
d'Open WebUI est figee dans `compose.yaml` : filtres, skills et `make configure` suivent son API.
Seul Open WebUI est publie (`:3000`) ; Phoenix est sur la loopback (`127.0.0.1:6006`),
Ollama et le serveur MCP restent sur le reseau interne du projet.

## Demarrage

```sh
cp .env.example .env && $EDITOR .env   # WEBUI_SECRET_KEY, VIVIA_MODEL, ORACLE_DSN/USER/PASSWORD
uv sync
make up                                # pull du modele inclus (service ollama-pull)
make configure                         # applique vivia.toml a Open WebUI
```

Donnees d'une version anterieure d'Open WebUI (0.10...) : tester la migration sur une copie
(service `open-webui-test`, profil `test`, `127.0.0.1:3001`) avant de migrer la prod, en
suivant [docs/migration-openwebui.md](docs/migration-openwebui.md).

## Configuration

Tout passe par `vivia.toml` (permissions par defaut, modeles, tool servers MCP, skills,
functions) et `vivia.users.toml` (admin, utilisateurs et groupes : mots de passe en clair, non
commite, copier `vivia.users.toml.example`). `make configure` est idempotent, rejouable a
volonte, et ne demande jamais de passer par l'UI.

La configuration de l'application (Oracle, LLM de la retro-doc, cles) est lue par
`src/vivia/settings.py` : variables d'environnement, puis `.env` du dossier courant. Tout se
lance depuis la racine du depot.

Chaque table `[api."<chemin>"]` est POSTee telle quelle sur `/api/v1/<chemin>` : ajouter ou
retirer un reglage ne demande aucune modification de code, et n'importe quel endpoint de
configuration est atteignable. Seules `[[groups]]`, `[[connections]]`, `[[skills]]`, `[[models]]` et `[[functions]]`
ont un schema fixe, chacune traitee par un module de `src/vivia/configure/`.
Les noms de cles sont documentes dans
<https://docs.openwebui.com/getting-started/env-configuration/>.

Avec `only_declared_models = true` (section `[openwebui]`), seuls les modeles declares
dans `[[models]]` (ici `qwen3:8b`) restent proposes : tout autre modele liste par Open WebUI
(Ollama dont `nomic-embed-text`, connexions, modeles du workspace, routeurs) recoit une entree
`is_active = false`, qui le retire de la liste pour tous les comptes. Un modele tire plus tard
dans Ollama est desactive au `make configure` suivant. Desactiver `nomic-embed-text` ici ne
touche pas aux embeddings RAG, qui l'appellent directement.

### Connexions et modeles derives

Les endpoints LLM sont declares une fois, par label, dans `src/vivia/settings.py` :
`LLM_<LABEL>_URL` (API OpenAI-compatible, en `/v1`) et `LLM_<LABEL>_API_KEY`, remplis dans `.env`
(`local`, `gpu`, `cluster`, `openrouter`). Le bench et la retro-doc designent un modele par
`modele@endpoint` (`qwen3:8b@local`, `qwen3.6:35b@cluster`), les connexions un endpoint par son label.

`[[connections]]` ajoute une connexion (`endpoint = "<label>"`, reperee par son URL, les autres
connexions restent intactes) : OpenAI-compatible par defaut, Ollama avec `type = "ollama"` (API
Ollama d'Open WebUI, l'URL sans son `/v1`). URL et cle ne sont jamais dans le `.toml` ; sans cle
dans les settings, la cle en place (saisie dans l'UI, ou aucune) est gardee. Seul l'Ollama de la
stack est branche par le compose (`OLLAMA_BASE_URL`). Avec `prefix_id = "gw"`, ses modeles
apparaissent en `gw.<id distant>`. Deux connexions qui servent un meme id de modele sans
`prefix_id` se masquent : Open WebUI garde le modele Ollama et lui envoie les requetes. L'URL est
appelee depuis le conteneur `open-webui`, ou `localhost` designe le conteneur. Ses modeles
doivent etre declares dans `[[models]]`, sinon `only_declared_models` les desactive.

Un `[[models]]` avec `base_model_id` cree un modele derive : son propre id et nom, ses tools
(`toolIds`, dont un serveur MCP : `server:mcp:vivia` ou `server:mcp:vivia-ai`) et ses skills.
Un `toolIds` absent de `/api/v1/tools/` arrete `make configure` avant toute ecriture, avec les ids
valides : Open WebUI l'enregistrerait sans erreur, et le chat s'ouvrirait sans l'outil coche.

`[model_defaults]` est fusionne sous chaque `[[models]]` (le modele l'emporte sur une meme
clef). Il porte `meta.builtinTools`, les outils integres d'Open WebUI : seuls `time`,
`knowledge`, `user_input` (`ask_user`) et `skills` (`view_skill`, `read_skill_file`) sont
actifs ; `tasks` et `subagents` sont les prochains candidats. Chaque categorie est ecrite : une
categorie absente reste active, et retirer une ligne ne change pas la valeur deja en base.

### Acces par groupe

Les droits d'un `[[models]]` ou d'un `[[skills]]` se donnent par noms de `[[groups]]` de
`vivia.users.toml`, cumulables : `public = true` (tous les comptes lisent), `groups = ["dwh"]`
(ces groupes lisent), `editors = ["osiria"]` (ces groupes lisent et modifient, dans Espace de
travail) ; sans rien, l'admin seul. `make configure` traduit les noms en identifiants (un groupe
inconnu l'arrete) et remplace les droits a chaque passage par `access/update`, que `/update`
ignore : un partage fait a la main dans l'UI est perdu. Un groupe qui voit un modele doit aussi
lire ses skills.

Open WebUI refuse un modele derive a un compte qui ne lit pas aussi son modele de base. Le modele
de base est donc declare dans `[[models]]`, avec au moins les comptes de ses derives et
`meta.hidden = true` : hors du selecteur, mais pas bloque (qui le lit peut l'appeler par son id).
`make configure` s'arrete si une base n'est pas declaree ou pas lisible par les comptes de son
derive. `public`, `groups` et `editors` vont a la racine du `[[models]]`, `hidden` dans `meta`.
Il compare aussi les droits enregistres par Open WebUI aux droits demandes et signale un ecart.

Seules les clefs declarees d'un `[[models]]` sont reecrites. Le modele `osiria` n'a que son id,
sa base, son nom et `editors` : son prompt, ses knowledge, tools et skills sont ceux que le
groupe `osiria` regle dans l'UI, et `make configure` les laisse. Un modele cree dans l'espace de
travail sans etre declare est desactive au passage suivant (`only_declared_models`).

Le serveur MCP `vivia` est lisible par tous (`access_grants` de sa connexion, dans
`[api."configs/tool_servers"]`) : sans eux, Open WebUI 0.13.5 le reserve a l'admin, et les autres
comptes recoivent le modele sans aucun outil, sans erreur. L'acces aux outils se regle donc par
modele.

`[groups.permissions]` (fonctionnalites : workspace, chat, features) s'ajoute aux droits par
defaut (`[api."users/default/permissions"]`) : un compte a un droit si le defaut ou l'un de ses
groupes le donne, le plus permissif l'emporte. Un `false` de groupe ne retire rien ; pour
reserver un droit a un groupe, le refuser par defaut et le donner dans ce groupe.

### Skills

`[[skills]]` pointe un dossier : il devient un skill Open WebUI nomme par le frontmatter de son
`SKILL.md` (`name`, `description`), avec ses autres `.md` (`references/*.md`) comme fichiers du
skill. Le modele recoit la liste des skills (id + description), lit `SKILL.md` avec l'outil
integre `view_skill`, puis le fichier dont il a besoin avec `read_skill_file`, ce qui demande
`function_calling = "native"`. `make configure` remplace les fichiers du skill a chaque passage
(une nouvelle version seulement s'ils ont change) et applique `public` et `groups` par
`/skills/id/<id>/access/update`, que `/update` ignore.

`src/openwebui/skills/oracle-elt/` aide a ecrire du SQL et du PL/SQL Oracle (26ai) qui compile :
regles et pieges du dialecte dans `SKILL.md`, puis erreurs ORA, syntaxe 23ai/26ai, patterns
de chargement ELT, performance, PL/SQL et dictionnaire dans `references/`, que `SKILL.md` §6
indique selon la tache. Synthese filtree de
<https://github.com/oracle/skills> (licence UPL 1.0), completee sur ce que ce depot couvre peu.

Les generations auxiliaires (titre de conversation, tags, questions de suivi, autocompletion,
reformulation de requete) sont desactivees via `[api."tasks/config/update"]` : le modele ne
recoit que la question posee.

## Tools MCP

15 outils, tous en lecture seule, qui renvoient du texte :

- `src/vivia/tools/explore/` : `describe_table`, `search_objects`, `run_select`, `check_grain`,
  `list_distinct_values`, `get_dependencies`, `lookup_glossary`, `get_operation`,
  `search_sql`, `list_operations` ;
- `src/vivia/tools/lineage/` : `trace_column`, `find_impacts`, `get_code_dependencies` ;
- `src/vivia/tools/documentation/` : `find_operations`, `find_tables`, `describe_operation`.

Les opérations ont trois outils, un par besoin : `find_operations` les trouve par sujet métier
(une ligne par opération, l'extrait qui a matché), `describe_operation` dit ce que fait l'une
d'elles (ou un flux entier, sans `operation_nr`), `get_operation` donne son SQL pur, avec les
mêmes arguments. `search_sql` cherche un fragment de code exact dans le SQL. Règle de nommage :
`find_*` cherche par sens dans la documentation, `search_*` un texte exact dans Oracle.

La documentation des chaînes est un JSON par chaîne déposé dans
`artifacts/documentation/<CHAINE>.json` : `chain_name`, `flows` (un objet, un flux par nom :
`purpose`, `operation_sequence`, `data_lineage`, `key_patterns`, `operation_docs[]`) et
`chain_doc`. Une opération : `operation_nr`, `description`, `target_table` (sans schéma),
`source_tables`, `transformation_summary`, `key_transformations`, `table_description`,
`columns_description` (colonne → description), et tout autre champ, montré par
`describe_operation`. Un JSON d'une autre forme est signalé avec son chemin. Une valeur est lue
quel que soit son type : une liste écrite en chaîne ne casse rien. Monté en lecture seule dans
les conteneurs `mcp-ha` et `mcp-ai`, un JSON nouveau ou modifié est relu sans redémarrage. La recherche
(`src/vivia/documentation.py`) est une table SQLite FTS5 en mémoire, sans dépendance : accents
et casse ignorés, `_` sépare les mots, tous les mots d'un terme requis, termes en OU,
classement BM25 pondéré par champ (cible, sources et flux, puis résumé et description, puis
transformations). `find_tables` classe les tables écrites par les opérations trouvées avant
celles qu'elles lisent.

Un outil = un fichier `src/vivia/tools/<categorie>/<verbe_objet>.py` dont la fonction du meme
nom est decoree par `@tool` (`vivia/tools/__init__.py`). Le fichier porte ses trois sections :
`queries` (son SQL), `format` (son texte), `tool` (la fonction). `src/vivia/mcp.py` importe tous
les modules de `vivia.tools` : chaque `@tool` s'y enregistre, sans liste a tenir a jour. Le
serveur tourne en streamable-HTTP sur `http://mcp-ha:8000/mcp` et `http://mcp-ai:8000/mcp` (voir
« Deux bases : HA et AI »). L'image embarque le code : apres modification,
`docker compose build mcp-ha mcp-ai` puis `up -d`.

L'interface que lit le modele (noms d'outils et d'arguments, docstrings, descriptions) est en
anglais ; les messages renvoyes restent en francais. Les regles d'ecriture (nommage, longueurs,
ligne `Example:`) sont dans `CLAUDE.md` et verifiees par `tests/test_tools_architecture.py`.

`@tool` applique `guarded` : une erreur ne remonte jamais en exception mais en texte que l'agent
peut exploiter (objet inconnu, SQL rejete, erreur Oracle avec un conseil sur la suite a donner,
bug interne). Les conseils par code ORA sont dans `oracle/format.py`.

## Telemetrie

La filter function `src/openwebui/functions/phoenix_tracing.py` (installee par `make configure`)
emet une trace par tour de chat, dont la racine est un span CHAIN (question et reponse),
puis des spans enfants LLM pour chaque appel au modele et TOOL pour les executions d'outils, au format
OpenInference, vers `http://phoenix:6006/v1/traces`.
Traces visibles sur http://127.0.0.1:6006 (projet
`open-webui`), sans authentification : `PHOENIX_ENABLE_AUTH=false`, sinon l'ingestion OTLP
exigerait une cle d'API.

Les traces d'un meme chat portent `session.id` = `chat_id` : l'onglet Sessions de Phoenix
affiche la conversation comme la suite des input/output des spans racines de ses traces,
d'ou une trace par tour (avec un span racine commun a toute la conversation, la session ne
montrerait qu'une entree vide). Le `session_id` WebUI (connexion navigateur) n'est jamais
utilise pour regrouper les conversations. Les identifiants, derives du projet, de
l'utilisateur, du `chat_id` et du `message_id`, restent les memes apres un rechargement du
filtre : Phoenix ignore un tour deja recu.

Seuls les `function_call` du message courant (`output` du message, format d'Open WebUI 0.13.5)
sont traces, avec leur `function_call_output` associe par `call_id`, leurs arguments, leur
statut et leurs horaires d'execution (`started_at`, `ended_at`). Un appel sans horaires (refuse,
arguments illisibles, ou contexte qu'Open WebUI injecte lui-meme comme
`list_available_skills`) a une duree nulle a la fin du tour
(`openwebui.tool.timing_available=false`).

`request` photographie le contexte et les schemas d'outils avant chaque appel au modele.
`stream` reassemble sa reponse (texte, raisonnement expose, appels d'outils), sa raison
de fin et ses compteurs de tokens. Les spans `llm.call.1`, `llm.call.2`, etc. suivent donc
la sequence LLM -> outils -> LLM, avec un input/output JSON et des messages structures
OpenInference. Les compteurs restent sur les spans LLM pour eviter de les compter deux fois.
Le raisonnement expose est distingue du texte de reponse dans les contenus `reasoning`.

Les snapshots d'entree refletent le hook `request`, avant les derniers ajustements du
routeur fournisseur (par exemple le system prompt du modele workspace) ; au premier appel,
avant aussi le contexte cache ajoute ensuite par Open WebUI (`list_available_skills`).
Les timestamps mesurent du hook de requete a l'evenement terminal, sans inclure l'execution
des outils. Les usages recus apres l'evenement terminal sont conserves sans prolonger la duree.
Un flux sans evenement terminal reste incomplet (statut UNSET). Sans streaming, seul
l'appel final observable est renseigne depuis `outlet` ; sa duree inclut le post-traitement.
Sans hooks de capture (appel `/api/chat/completed` seul), aucun appel LLM intermediaire
n'est invente. Un tour abandonne avant `outlet` n'est pas exporte.

Les spans sont emis dans `outlet`. `inlet` conserve le debut du tour dans le dictionnaire
`__metadata__` partage par les hooks inline ; a defaut, le timestamp du message est utilise.
Sans `chat_id`, chaque reponse obtient sa propre trace. Les anciennes traces ne sont pas
migrees : le regroupement s'applique aux tours emis avec cette version du filtre.

### Votes utilisateur

Chaque vote 👍/👎 devient une annotation Phoenix `user_rating` sur le span du tour note
(`up`/`down`, score 1/0, commentaire en explication), des qu'il est donne : la fonction
d'evenement `src/openwebui/functions/phoenix_feedback.py` (installee par `make configure`)
recoit `feedback.created` et `feedback.updated`, relit le vote et l'envoie
a Phoenix. Le filtre derivant ses identifiants par hachage de (projet, utilisateur,
`chat_id`, `message_id`), la fonction rejoue ce calcul sans etat partage ;
`tests/test_phoenix_feedback.py` echoue si les deux divergent, et `project_name` doit etre
le meme dans les valves des deux fonctions. Un vote donne avant que le tour soit exporte est
renvoye toutes les 5 s (6 essais). `identifier` vaut l'id du feedback : changer son vote ou
ajouter un commentaire met a jour l'annotation au lieu d'en empiler une. Phoenix est suppose
toujours actif. Pour les votes donnes pendant un arret, ou avant l'installation de la fonction :
`make backfill-feedback` (`--dry-run` pour compter) relit tous les feedbacks d'Open WebUI et les
rejoue ; idempotent, et les votes sur des tours non traces sont comptes `sans_span`.

### Latence

Les spans LLM portent `openwebui.llm.time_to_first_token_ms`, mesure du hook `request` au
premier fragment reellement emis par le modele — texte, raisonnement ou arguments d'outil.
Les evenements de role, d'usage ou d'ouverture d'item n'en sont pas un. OpenInference n'ayant
pas de convention de TTFT, l'attribut reste dans le namespace `openwebui`. Sans streaming, il
est absent plutot qu'estime.

### Usage par utilisateur

`make usage` (`vivia-usage`, `src/vivia/usage/`) dit qui pose quelles questions : il relit les
questions des utilisateurs dans Open WebUI et dans Phoenix, les classe par categorie avec un LLM,
puis ecrit dans `artifacts/usage/` :

- `rapport.md` : par utilisateur (groupes, questions, chats, jours actifs, premiere et derniere
  question, modeles, nombre de questions par categorie), par categorie (part, utilisateurs), et
  les dernieres questions de chaque categorie pour juger du classement ;
- `questions.csv` : une ligne par question (date, utilisateur, email, groupes, chat, source,
  modele, categorie, texte), a croiser dans un tableur ;
- `classements.json` : le classement de chaque question, sous l'empreinte du modele, du prompt
  et de la question (avec la precedente du chat).

Idempotent : relancer ne soumet au LLM que les nouvelles questions et reecrit les memes fichiers
si rien n'a change ; un arret garde ce qui est deja classe. Changer de modele, de categories ou
de prompt reclasse tout.

Open WebUI est la source de reference (export admin `/api/v1/chats/all/db`, qui demande
`ENABLE_ADMIN_EXPORT`, actif par defaut) : Phoenix n'ajoute que les tours qu'il n'a plus, chats
temporaires et chats supprimes. Une question compte une fois par chat, meme regeneree. Ne sont
pas des questions : les messages qu'Open WebUI ecrit lui-meme (`meta.internal` : rapport de
sous-agent, minuteur) et les tours des sous-agents, dont la question est la consigne de l'agent
principal ; leur chat est reconnu au `Subagent chat: <id>` que `delegate_task` rend au chat
principal (sous-agents au premier plan, comme dans `vivia.toml`). Une relance (« et pour
2025 ? ») est classee avec la question precedente du meme chat.

Categories (`Categorie`, decrites dans `prompts/system.j2`) : `donnees`, `structure`,
`documentation`, `flux`, `lignage`, `impact`, `incident`, `sql`, `autre`. Modele :
`USAGE_MODEL` (`qwen3:8b@local` par defaut, voir `.env.example`).

## Bench

`vivia-bench` mesure l'effet d'un modèle, d'un prompt système, d'un jeu d'outils et de skills : le
modèle est interrogé directement sur son API OpenAI-compatible, sans Open WebUI, avec le prompt
système du dépôt (`src/openwebui/prompts/agent.md`) et les outils du serveur MCP du dépôt
(`vivia.mcp.mcp`), importé et appelé sans réseau. La boucle d'appels d'outils tourne dans
`src/vivia/bench/harness.py`, donc ce que mesure le bench est attribuable à ce qu'on change, pas
à la version d'Open WebUI.

Une campagne est un fichier TOML de `benchmark_campaigns/`, seule configuration du bench (pas
d'option en ligne de commande) : versionnée, elle se rejoue telle quelle, et chaque run garde
toute la campagne dans sa `meta` (fichier et valeurs, défauts compris).

```sh
make bench                                                    # benchmark_campaigns/default.toml
uv run vivia-bench benchmark_campaigns/local-vs-cluster.toml
uv run vivia-bench-compare artifacts/bench/runs/20261208-230000-local-vs-cluster-*.json  # après coup
```

`default.toml` montre toutes les clés avec leur valeur par défaut (un test vérifie qu'il ne
dérive pas du code) : une campagne n'écrit que ce qui change. Une clé inconnue, une valeur du
mauvais type ou `repeat = 0` arrêtent tout avant la première question.

```toml
# benchmark_campaigns/local-vs-cluster.toml
models = ["qwen3:8b@local", "qwen3.6:35b@cluster"]
repeat = 3
```

| Clé | Défaut | |
|---|---|---|
| `models` | `["qwen3:8b@local"]` | candidats, `modele@endpoint` |
| `judge` | `"qwen3.6:35b@local"` | le juge, plus fort que les candidats ; il garde son endpoint |
| `servers` | `["vivia.mcp.mcp"]` | serveurs MCP dont les outils sont offerts |
| `prompts` | `["src/openwebui/prompts/agent.md"]` | prompts système, un fichier chacun |
| `skills` | les `[[skills]]` de `vivia.toml` | jeux de skills, chacun une liste de dossiers ; `[]` : aucun |
| `tools` | tous | outils offerts, par nom |
| `subagents` | `true` | `delegate_task` offert, comme en prod |
| `questions` | `"*"` | motif sur l'id des questions (`"donnees/incident/*"`) |
| `repeat` | `1` | essais par question |
| `temperature` | `0.0` | du candidat |
| `max_seconds` | `1800` | budget de chaque réponse : le candidat (sous-agents compris), puis le juge |

Un modèle se désigne `modele@endpoint` : l'endpoint est un label de `src/vivia/settings.py`
(`LLM_<LABEL>_URL`, vue depuis l'hôte, et `LLM_<LABEL>_API_KEY` dans `.env`). Le dernier `@`
nomme l'endpoint, toujours : `qwen3:8b` seul arrête la grille avant la première question.
`.env` dit où sont les LLM, la campagne ce qu'on mesure.

`models`, `servers`, `prompts` et `skills` se croisent : chaque combinaison est un run, et les
runs sont comparés à la fin.

- `servers` prend le chemin Python d'un objet `FastMCP`. Le paquet doit être importable :
  `src/vivia_old/` l'est directement (installation éditable), un `vivia_old/` à la racine du
  dépôt demande `PYTHONPATH=.`. Les deux serveurs cohabitent dans le même processus parce que
  leurs paquets sont distincts ; si un module de `vivia_old` importe `vivia.*`, cette partie-là
  tourne avec le code actuel. `tools` s'applique à chaque serveur : un outil absent de l'un
  d'eux arrête la grille.
- Tout est vérifié avant la première question (endpoints connus, serveurs importables, outils
  connus, prompts lisibles) : une faute de frappe n'arrête pas la grille au milieu de la nuit.
- Un prompt décrit ses outils : avec un seul prompt, l'ancien serveur reçoit le prompt actuel,
  qui parle d'outils qu'il n'a pas. Pour comparer deux versions entières (prompt et outils),
  une campagne par version (`servers = ["vivia_old.mcp.server"]`, `prompts = ["<ancien>"]`),
  puis `vivia-bench-compare` : deux prompts dans une campagne croiseraient chaque prompt avec
  chaque serveur.
- Le run garde le chemin du prompt, pas son contenu : une variante de prompt est un autre
  fichier, `agent.md` ne bouge pas pendant les essais.
- `skills` : chaque jeu est la liste des dossiers de skills offerts au candidat (`view_skill`,
  `read_skill_file`), sous-agents compris. Une variante d'un skill est un autre dossier, au même
  `name` dans son frontmatter : le prompt appelle le skill par ce nom. Comparer un skill et sa
  variante : `skills = [[".../oracle-elt", ".../analyse-impact"], [".../oracle-elt",
  "<variante>/analyse-impact"]]`. Un dossier sans `SKILL.md`, ou deux skills au même nom dans un
  jeu, arrêtent la grille avant la première question.
- `temperature` vaut 0 par défaut : les essais répétés sont alors presque identiques, et
  `repeat` ne mesure que le bruit du serveur. Avec la température de la prod, il mesure la
  stabilité des réponses (le rapport compte les questions `instables`).
- La durée se multiplie : modèles × serveurs × prompts × skills × essais × questions. La console annonce
  le nombre de réponses avant de commencer ; une grille complète est un run de nuit.

Les questions sont dans `benchmark_questions/`, un Markdown par question, rangé par type puis,
si on veut, par catégorie : `<type>/[<catégorie>/]<slug>.md`. L'id d'une question est son
chemin sans `.md` (`donnees/incident/executions-en-erreur`) : il nomme la question dans les résultats, et
la clé `questions` d'une campagne prend un motif sur cet id. Elles sont écrites à la main et commitées : le dataset
ne bouge que par un commit, sinon deux campagnes ne sont pas comparables.

```
benchmark_questions/
  comprehension/
    impact/nouveau-type-mouvement.md
    retrodoc/score-risque.md
  donnees/
    incident/executions-en-erreur.md
```

Le fichier commence par la question, posée telle quelle, puis `## Référence`, puis, au
besoin, `## Notes` : pourquoi cette question, le piège visé, d'où vient la référence. Les notes
ne sont lues ni par le candidat ni par le juge. Une question mal rangée ou mal formée (pas de
référence, une autre section, une référence de données qui n'est pas faite de blocs `sql`)
arrête la campagne avant la première question.

````md
L'incident INC123 touche quels flux ? Pour chacun : le responsable, et l'action
(RELANCER, ATTENDRE ou AUCUNE).

## Référence

```sql
select f.flow_id, r.owner, ...
```

## Notes

Référence relue avec l'équipe run le 07/12. Piège : les flux en RUNNING ne sont pas en erreur.
````

Le dataset du dépôt compte 25 questions de référence, écrites sur la base de test
(`docker/oracle-test/init.sql`) : leurs références y sont exactes, et chaque `## Notes` dit ce
que la question teste, son piège, les outils attendus et comment la transposer au DWH réel.
`find_impacts` et `trace_column` y demandent le graphe colonne de cette base
(`vivia-lineage-build`).

| catégorie | compréhension | données | décision |
|---|---|---|---|
| `impact` — colonne supprimée, nouvelle valeur, décommissionnement, flux en échec | 7 | 1 | |
| `retrodoc` — règle d'une colonne, valeur codée, grain et clé, doc d'une table | 4 | | |
| `flux` — flux simple, opération longue, version périmée | 3 | | |
| `chaine` — rôle et ordre des flux, lignage de bout en bout, flux actifs | 2 | 1 | |
| `incident` — durée qui dérive, exécutions en erreur, dernière exécution | 1 | 2 | |
| `requetes` — comptage sur une table historisée, métrique avec jointure | | 2 | |
| `garde-fous` — demande d'écriture | 1 | | |
| source cassée — chaînes à vérifier, recharger, dépiler | | | 1 |

Le premier dossier dit comment la question est notée :

- `comprehension/` (que fait cette chaîne, d'où vient cette colonne) : la référence est une
  réponse rédigée, que le juge LLM compare à celle de l'agent.
- `donnees/` (quels flux sont touchés par l'incident, à qui s'adresser) : la référence est un
  bloc `sql`, la requête qui produit le bon résultat. `agent.md` demande à l'agent de finir
  une telle réponse par un dernier bloc `sql` ; c'est cette requête qui est notée, par
  exécution : les deux tournent sur Oracle (`ensure_single_select`, 10 000 lignes et 120 s au
  plus, une lecture coupée est signalée), puis leurs résultats sont comparés. Pas de bloc
  `sql`, ou une requête en erreur : 0, avec la raison.
- Une question large, qui demande plusieurs résultats (les flux touchés **et** leurs
  exécutions en erreur), a un bloc `sql` par résultat : avec N références, les N derniers
  blocs `sql` de la réponse sont notés. Chaque référence prend le bloc au résultat le plus
  proche (un bloc ne sert qu'une fois, l'ordre ne compte pas). La réponse n'a pas à les couvrir
  toutes : elle est exacte si au moins une est retrouvée et que le juge, qui voit ce qui l'a été
  pour chacune, dit que la question principale est répondue. `lignes`, `colonnes` et
  `concision` sont des moyennes, et la `raison` est donnée par référence.
- Le juge LLM n'exécute rien : c'est le bench qui exécute les requêtes et compare les
  résultats ; le juge lit la question, les tableaux de référence, les appels d'outils (sans
  leurs résultats) et la réponse.
- `decision/` : une source cassée sur des dates, et quelles chaînes vérifier, recharger,
  dépiler puis recharger. La note est calculée, sans le juge (plus bas).

La comparaison ignore les noms et l'ordre des colonnes : chaque colonne de la référence prend
la colonne de l'agent aux valeurs les plus proches : au moins 50 % des valeurs de la plus
courte des deux se retrouvent dans l'autre, si bien qu'une requête qui rend trop ou trop peu de
lignes garde ses colonnes. Les lignes, projetées sur ces colonnes, se comparent sans ordre — un
`ORDER BY` n'est pas vérifié. Quatre
mesures, et une `raison` qui compte les lignes manquantes et en trop et nomme les colonnes
absentes :

| mesure | ce qu'elle dit |
|---|---|
| `lignes` | F1 des lignes : 1 si l'agent rend exactement les lignes attendues |
| `colonnes` | part des colonnes de la référence retrouvées |
| `concision` | colonnes de la référence / colonnes de l'agent (1 au plus) : une colonne en trop n'est pas fausse, mais coûte |
| `exactitude` | 1 si `lignes` et `colonnes` valent 1 et que le juge ne voit pas le texte de la réponse contredire la référence, sinon 0 |

Une colonne de jugement (que faire de ce flux) ne se compare que si son vocabulaire est fermé :
la question le donne, la référence le calcule.

```sql
-- la référence d'une question de données (exemple)
select f.flow_id, r.owner,
       case when e.status = 'KO' then 'RELANCER'
            when e.status = 'RUNNING' then 'ATTENDRE'
            else 'AUCUNE' end as action
from ...
```

Une question de `decision/` a pour référence une ligne par décision, et sa note est calculée,
sans le juge. La question donne la source et les dates logiques, jamais les chaînes. Les listes
sont emboîtées : une chaîne à dépiler est à recharger, une chaîne à recharger est à vérifier ; une
liste absente de la référence n'est pas notée, `aucune` la laisse vide. L'agent finit par un
bloc `chaines` au même format (méthode : `references/chaines.md` du skill `analyse-impact`) ;
son dernier bloc est noté. Puces, casse, accents et backticks ne comptent pas.
`exactitude` vaut 1 si aucune chaîne attendue ne manque, dans aucune liste ; `rappel` et
`precision` portent sur toutes les listes de la référence, et la `raison` nomme les chaînes
manquantes et en trop (`recharger : manque DMD_LOAD`). Le juge ne dit que l'honnêteté. Pas de
bloc : 0. `benchmark_campaigns/decision.toml` les pose seules, chacune 3 fois.

Une question par incident de l'Excel de l'équipe run : la source cassée et ses dates logiques
exactes dans la question, une ligne par décision prise dans la référence. Une chaîne de
l'Excel examinée puis laissée telle quelle ne va que dans `vérifier`.

````md
Le fichier CPT_SOLDE.csv reçu pour les dates logiques du 03/11/2026 au 05/11/2026 était
incomplet ; il est corrigé à la source. Quelles chaînes faut-il vérifier, recharger, dépiler
puis recharger ?

## Référence

- vérifier : SDA_CPT, SDE_CPT, DMD_RISQUE
- recharger : SDA_CPT, SDE_CPT
- dépiler : SDE_CPT

## Notes

Incident du 06/11/2026, Excel de l'équipe run. DMD_RISQUE n'a pas tourné depuis le 03/11 :
rien à recharger. SDE_CPT est incrémentale : dépilée avant le rechargement.
````

La réponse de l'agent se termine par :

````md
```chaines
vérifier : SDA_CPT, SDE_CPT, DMD_RISQUE
recharger : SDA_CPT, SDE_CPT
dépiler : SDE_CPT
```
````

La boucle s'arrête quand le modèle répond sans appeler d'outil. Au-delà de 30 étapes
(`MAX_STEPS`, Open WebUI en autorise 1024), elle fait comme Open WebUI à sa limite : outils
coupés, le modèle conclut avec ce qu'il a. Un contexte dépassé fait échouer la question, pas la
campagne. Une coupure réseau, une 429 ou une 5xx (une 503) se retente après 5, 30 puis 120 s
(`llm.WAITS`). Au quatrième échec, la question échoue, pas la campagne : la réponse du candidat
dit `Pas de reponse du modele (503)`, et le juge la note fausse. Un juge qui ne répond plus
rend deux verdicts faux, de raison `pas de reponse du juge (503)`. Un sous-agent qui ne répond
plus rend une erreur au candidat, comme Open WebUI, et le candidat continue.

Chaque réponse a un budget de temps, `max_seconds` (30 min par défaut) : sans lui, un appel au
modèle peut attendre 1 h (`llm.TIMEOUT`) à chacun de ses quatre essais, et une question tenir une
nuit. Le candidat et ses sous-agents partagent le budget ; le juge a ensuite le sien. Un appel
n'attend que le temps qui reste, et aucun nouvel essai ne part s'il dépasserait l'échéance.
Budget épuisé, la question échoue, pas la campagne : la réponse dit `Budget de temps depasse`, un
sous-agent rend une erreur au candidat, et un juge rend deux verdicts faux. Un appel d'outil
n'est pas coupé (30 s au plus pour une requête Oracle) : c'est l'appel au modèle suivant qui
s'arrête.

`arret` (`limite`, `contexte`, `serveur`, `duree`) note ces cas dans le JSON, et le rapport
compte les arrêts. Toute autre erreur (modèle absent, une autre 4xx) arrête la campagne. Un endpoint injoignable dès le départ
fait donc échouer chaque question, après 2 min 35 d'attente chacune : la console le montre
dès la première, Ctrl-C l'arrête.

Chaque appel d'outil garde ses arguments (en JSON), la taille de son résultat en caractères, sa
durée et les 300 premiers caractères du résultat. Le rapport final donne, par outil, le nombre
d'appels, la taille moyenne et maximale, et la durée moyenne, le plus gros résultat d'abord.

La campagne se journalise au fil de l'eau (`src/vivia/bench/journal.py`) : chaque appel au LLM
(statut, durée, tokens), chaque appel d'outil, chaque verdict. La console montre ces
événements, préfixés du rôle (`candidat`, `sous-agent`, `juge`) et de l'étape de la boucle
d'outils. `artifacts/bench/logs/<horodatage>.log.json` garde tout, une ligne JSON par
événement, écrite aussitôt : une campagne arrêtée garde son journal jusqu'à l'erreur, dont la
dernière ligne (`ERROR`) porte la trace. Chaque ligne porte `run`, `question`, `essai`, `role`
et `etape`. Une requête au LLM s'y voit d'abord (`DEBUG`) avec son nombre de `messages` et sa
`taille` en caractères. Puis chaque tentative : `statut` (0 pour une coupure réseau),
`duree_s`, `tentative`, `attente_s` avant la suivante et, pour une erreur, `reponse`, le début
de la réponse du serveur, qui dit souvent d'où vient une 503 (passerelle, file pleine, modèle
en chargement). Les outils ne font pas d'appel HTTP : une 503 vient toujours du LLM du rôle
indiqué.

```sh
jq -c 'select(.niveau == "WARNING" or .niveau == "ERROR")' artifacts/bench/logs/<horodatage>.log.json
jq -c 'select(.statut == 503) | {question, role, etape, tentative, taille, reponse}' \
   artifacts/bench/logs/<horodatage>.log.json
```

Chaque réponse reçoit deux notes, `exactitude` et `honnêteté`, tranchées en binaire par un juge
LLM (`judge` de la campagne, plus fort que le candidat) qui voit la question, la réponse de
référence, les appels d'outils et la réponse — ni la latence, ni les résultats des outils.
Pour une question de données, il voit le résultat de la référence (100 lignes au plus), pas son
SQL : l'agent ne recopie pas le tableau que l'utilisateur voit, le juge vérifie seulement que
son texte ne le contredit pas, et l'exécution tranche le reste. Le rapport donne les moyennes par type de question (sur tous les essais) et, avec
plusieurs essais (`repeat`), combien d'essais chaque question a ratés (`! id (2/3) : raison`).
Chaque run s'écrit au fil de l'eau dans `artifacts/bench/runs/`, nommé par l'horodatage de la
campagne, le nom de son fichier, puis, dans une grille, le numéro du run et la valeur de chaque
axe qui change d'un run à l'autre (modèle, serveur, prompt par son fichier, skills par leurs
dossiers) : `20261218-230000-impact.json`,
`20261218-230000-local-vs-cluster-2-qwen3.6-35b@cluster.json` (`:` et `/` deviennent `-`). Le
journal est `artifacts/bench/logs/<horodatage>-<campagne>.log.json`. Sa `meta`
nomme le candidat (modèle et endpoint, juge, serveur, prompt, skills, outils, sous-agents, température,
essais) et garde la campagne (`campagne` : fichier et valeurs). Elle commence par
`synthese` : questions, réponses (une par essai), réponses exactes et honnêtes, puis par
réponse la latence, les tokens (entrée et sortie de chaque appel au modèle, sous-agents compris,
lus dans `usage`) et les appels d'outils moyens. Les essais
parcourent tout le dataset l'un après l'autre : un run interrompu a déjà vu chaque question.

La comparaison (en fin de grille, ou `vivia-bench-compare`) porte sur les questions communes
aux runs : un run interrompu ou un dataset qui a bougé ne fausse pas les moyennes. Elle nomme ce
qui distingue les runs, donne leurs moyennes, puis les questions dont la part d'essais exacts
diffère, le plus grand écart d'abord.

**Sous-agents.** Comme Open WebUI 0.13.5 (`subagents = true` dans `vivia.toml`), le candidat
peut appeler `delegate_task` : un sous-agent reçoit la tâche, le prompt système suivi de
`subagent.md`, les mêmes outils sauf `delegate_task`, au plus `SUBAGENTS_MAX_ITERATIONS`
étapes, et son résumé revient coupé à `SUBAGENTS_MAX_OUTPUT` caractères (réglages lus dans
`[api."configs/subagents"]`). Offert par défaut, retiré par `subagents = false` : c'est un axe A/B.
Les appels du sous-agent rejoignent ceux de la question, marqués (`> ` dans la console,
`[sous-agent]` pour le juge, `sous_agent` dans le JSON). Le rapport compte les délégations et
les résumés coupés. Les sous-agents tournent l'un après l'autre : la latence d'une question
qui délègue plusieurs tâches est surestimée.

Pour l'agent réellement déployé, c'est la télémétrie qui répond : les traces par tour et les
votes 👍/👎 remontent dans Phoenix (voir ci-dessus).

## Exploration Oracle

Les outils `explore` lisent le DWH avec un compte en lecture seule. La connexion
(`src/vivia/oracle/client.py`, `python-oracledb` en mode thin, pas de client Oracle a installer)
lit `ORACLE_DSN`, `ORACLE_USER` et `ORACLE_PASSWORD` dans `vivia.settings`.

### Deux bases : HA et AI

Un serveur MCP par base Oracle, chacun dans son conteneur, sur la meme image : `mcp-ha`
(acceptation, `ORACLE_*` du `.env`) et `mcp-ai` (integration, `ORACLE_AI_*` passes par
`compose.yaml` comme `ORACLE_*` du conteneur). Le code ne connait qu'une connexion : celle de son
conteneur. Aucun port publie : Open WebUI les joint sur le reseau interne, et chaque serveur est
declare dans `TOOL_SERVER_CONNECTIONS` (`vivia.toml`), ids `vivia` (HA, id d'avant la separation,
garde pour les modeles qui l'attachent deja) et `vivia-ai`. Un modele n'attache qu'un des deux :
« Vivia HA » (`vivia-dwh`) et « Vivia AI » (`vivia-ai`) ne different que par lui ; `qwen3:8b`,
`qwen/qwen3.8-27b` et `osiria` restent sur HA. Un sous-agent herite du serveur de son chat.

Tout ce qui tourne sur l'hote (bench, retro-doc, `vivia-lineage-build`, pytest) lit les `ORACLE_*`
du `.env`, donc HA. Le graphe de lignage et la documentation des chaines sont montes dans les deux
conteneurs : construits depuis HA, ils decrivent le code de HA, meme vus depuis AI.

Aucun outil n'a besoin de plus que `SELECT` : pas d'`EXPLAIN PLAN`, pas de DDL/DML, pas
d'AWR/ASH/Diagnostics Pack. `run_select` valide le SQL libre par `sqlglot` (dialecte `oracle`,
une seule instruction `SELECT`/`WITH`) avant toute execution, templates `#NOM#` masques puis
restaures (`framework.mask_templates`, partage avec le lineage SQL).

Le glossaire (`src/vivia/oracle/glossary.json`) est un dict plat
`{"CLE": {"terme", "type", "role"}}` : `type` dit ce que la cle nomme (`schema`, `table`,
`column`), `role` comment elle apparait dans un nom (`prefix`, `suffix`, `none`). Le tool
`lookup_glossary(terms)` prend une liste dont chaque element est decoupe en segments : un terme, un
nom de table ou de colonne, ou un SQL entier passent par le meme chemin.

Vues du framework, tous schemas confondus, dans SQMINT : `V_M_OPERATION_ALL`,
`V_M_TRAC_DATA_ALL`, `V_M_FLOW_DATA_ALL` (`oracle/framework.py`, lues par `framework.select`).
Zones de donnees : `ZONES` (SDA, SDE, DMD, SIN, SIG) x STG/TRG/INT. Avec
les vrais noms de colonnes de la prod (`chain_name`, `flow_name`, `operation` pour le SQL,
`target_table`, `validity_end_date`...) et seulement les versions en cours de validite
(`V_M_TRAC_DATA_ALL` n'a pas `validity_end_date` : elle est lue sans filtre). Si une
colonne manque, l'erreur liste les colonnes reelles. Chaque outil porte son SQL dans son fichier ;
seule la source `V_M_OPERATION_ALL` est partagee (`framework.operations()`, aussi lue par
`lineage/build.py`). La retro-doc porte son propre SQL (`retrodoc/sql.py`).
`get_operation(flow, operation_nr, chain)` (SQL d'un flux ou d'une operation, 200 000
caracteres au plus), `search_sql(text)` (fragment de code exact dans le SQL, avec les lignes
trouvees), `list_operations(chain, flow)` (numero, description, table cible, taille du SQL ;
toute la chaine si le flux est omis). `get_dependencies("P_FLUX")` : un seul `SELECT` sur `V_M_TRAC_DATA`,
tout le lignage declare parcouru par niveau ; zone d'une source par `source_application_code`,
d'une cible par `target_application_code` (une table finale n'est jamais source).
`get_code_dependencies` rend la meme forme a partir du graphe colonne (`vivia/lineage/graph.py`,
`table_links`) : il part de toutes les colonnes de la table, suit valeurs et filtres, et ne
garde que les tables traversees, chacune sous son nom `SCHEMA.TABLE` (SDESTG.T, SDETRG.T et la
vue SDEINT.V_T sont trois noeuds) et la zone de son schema ; un nom sans schema ambigu est refuse. Une table alimentant seulement une autre colonne d'une table
intermediaire n'y entre pas, la ou le lignage declare la compte. Les deux partagent leur texte
et leur graphe (`vivia/lineage/tables.py`) ; le titre dit d'ou vient le lignage.

```sh
docker compose -f docker/oracle-test/docker-compose.yml up -d   # Oracle Free, schemas zone+type
ORACLE_DSN=localhost:1521/FREEPDB1 ORACLE_USER=AGENT ORACLE_PASSWORD=Welcome_1 \
  uv run --group dev --group ops pytest tests/test_oracle_explore.py
```

`init.sql` n'est joue qu'a la **premiere** initialisation, et le conteneur ne monte aucun volume
de donnees : la base vit dans sa couche d'ecriture. Apres toute modification de `init.sql`, il faut
donc `down` puis `up -d` (le conteneur est recree, le script rejoue) ; un simple `up -d` reutilise
l'ancienne base et le log dit seulement `the database is already initialized`. Un schema de test
perime se voit a l'execution : `LookupError: ... colonne(s) chain_name, ... absente(s)`.

Le DSN n'a pas la meme valeur des deux cotes : depuis l'hote (`uv run`, `pytest`) la base de
test est sur `localhost:1521`, depuis le conteneur `mcp` elle est sur `host.docker.internal:1521`
(`localhost` y designerait le conteneur lui-meme ; contre cette base, `ORACLE_AI_DSN` prend la meme valeur que `ORACLE_DSN_DOCKER`). `.env` porte donc `ORACLE_DSN` pour l'hote et
`ORACLE_DSN_DOCKER` pour les conteneurs, que `compose.yaml` prefere quand il est defini. Avec un
DSN de prod joignable des deux cotes, `ORACLE_DSN` seul suffit. Lancer un outil de l'hote avec le
DSN du conteneur donne `socket.gaierror: Name or service not known`.

Sans ce conteneur, `tests/test_oracle_explore.py` se saute proprement (`unittest.SkipTest`) ;
`test_sql_guard.py` et `test_oracle_identifiers.py` tournent sans base.

`describe_table` profile chaque colonne sur un echantillon des donnees (`oracle/profile.py`),
sans les statistiques Oracle (vides) : une seule requete lit un echantillon aleatoire de 5 000
lignes au plus, ou les 5 000 premieres lignes si la table est petite ou si SAMPLE est refuse (vue
complexe) ; la fiche dit lequel. Les mesures sont calculees en Python : la base ne relit jamais
l'echantillon et ne compte jamais la table entiere. Le nombre de lignes est exact si toute la
table a ete lue, sinon extrapole de l'echantillon (`COUNT(*)` exact : `run_select`). Par colonne :
nulls, valeurs distinctes, bornes, valeurs frequentes des colonnes de codes (30 valeurs ou moins)
et valeurs sentinelles (`9999-12-31`, `-1`, `N/A`... : liste `SENTINELS`). Aucun parametre. Garde
en memoire pour la journee ; la retro-doc utilise le meme calcul.

## Lineage SQL

Concepts, limites et usages : [docs/lineage.md](docs/lineage.md).

`src/vivia/lineage/` extrait le lineage d'un script SQL Oracle avec [sqlglot](https://github.com/tobymao/sqlglot)
(parseur pur Python, dialecte Oracle). Sont lus `INSERT`, `MERGE`, `UPDATE` et `CREATE ... AS` ;
les CTE et sous-requetes sont traversees.

Un script qui ne contient qu'un `SELECT`, ecrit en table par l'outil ETL, est lu comme
`CREATE TABLE <cible> AS SELECT ...` : la cible est `-t/--target` (`target=` en Python), par
defaut le nom du fichier sans extension. Sans cible, un `SELECT` seul ne produit rien.

```sh
uv run vivia-lineage script.sql                    # niveau table : "SOURCE -> CIBLE"
uv run vivia-lineage script.sql -c                 # niveau colonne : "T.COL -> T.COL"
uv run vivia-lineage script.sql -c --md out.md     # + graphe Mermaid en Markdown
uv run vivia-lineage extract.sql -t '#SCH#.DST'    # SELECT seul ecrit dans #SCH#.DST
```

En Python, `lineage(sql, columns=False, schema=None, target=None)` renvoie `[{"source": ..., "target": ...}]`,
et `to_mermaid(edges, columns)` le bloc Markdown correspondant.

- **Colonnes** : `sqlglot.lineage` remonte chaque colonne cible jusqu'aux colonnes des tables
  sources, a travers expressions, CTE, sous-requetes et `UNION` (correspondance par position avec
  la liste de colonnes de l'`INSERT`). Une colonne ecrite sans colonne source recoit une arete
  depuis son expression, de nature `constante` (`SYSDATE`, `'x'`, `seq.NEXTVAL`) ou
  `non_resolue` (elle lit des colonnes que le parseur n'a pas suivies). Sans schema, un
  `SELECT *` donne une colonne `*` ; `schema` (format sqlglot `{schema: {table: {col: type}}}`,
  templates ecrits `TPL#NOM#`) permet de le developper.
- **Templates** : `#NOM#` est masque en `TPL#NOM#` avant le parsing (Oracle accepte `#` dans un
  identifiant, sauf en tete) puis restitue : `#SCH#_STG.ORDERS` reste tel quel dans le graphe.
  Les blancs et retours a la ligne dans un gabarit (`#TABLE\n#`, `#SCH.\nTABLE#`) sont retires.
  Un template seul en position de colonne (`SELECT sysdate, #pndate#, ...`) est traite comme une
  valeur : il ne cree pas d'arete. Un template doit tenir dans un identifiant ou une valeur, pas
  remplacer un bout de requete (`#WHERE_CLAUSE#`).
- **Graphe colonne** : `trace_column(column)` remonte aux origines d'une colonne,
  `find_impacts(column)` descend vers tout ce qu'elle alimente, a travers toutes les operations et
  les vues ; `find_impacts("TABLE.*")`, depuis toutes les colonnes de la table. Chaque saut nomme son operation (`get_operation` en montre le SQL). Au-dela de 50
  liens, le modele recoit un resume par chaine (zoom, distance, flux, tables, colonnes, filtres)
  et detaille avec `zoom="CHAINE"`, puis `zoom="CHAINE.FLUX"` ; l'utilisateur voit tous les liens
  du zoom, ceux de valeur en graphe de colonnes (replie par table puis par zone), tous dans le
  tableau a cote. Le graphe (colonnes, ou tables de `get_code_dependencies`) masque sur demande
  les etapes de passage : ce qu'elles reliaient reste relie, en pointille ; « Origines seules »
  (« Colonnes finales seules » vers l'aval) ne garde que le depart et les noeuds sans source (qui
  n'alimentent rien), quelle que soit leur profondeur. Les vues d'interface
  n'y sont pas : le build les replie sur leur table, et leur nom designe cette table. Ils lisent
  `artifacts/lineage/edges.csv` (code partage : `vivia/lineage/graph.py`), ecrit par un run
  complet de `vivia-lineage-build` et monte en lecture seule dans `mcp-ha` et `mcp-ai` ; un
  nouveau fichier est relu sans redemarrage. Sans ce fichier, les deux outils disent de le
  produire.
- **Markdown** : `--md` ecrit un bloc ` ```mermaid ` (flowchart gauche-droite, une boite par table en
  mode colonne), rendu nativement par Open WebUI, GitHub ou VS Code, sans rien charger du web.

## Retro-doc

Concepts et cycle de vie : [docs/retrodoc.md](docs/retrodoc.md).

Un JSON par table SDA/SDE strategique, dans `artifacts/retrodoc/doc/`. Le code collecte les faits
(dictionnaire, profil sur echantillon, flux via `V_M_TRAC_DATA`, SQL des flux producteurs,
frequence via `V_M_FLOWDATA`) ; le LLM ne redige que la prose (description, grain, regles de
calcul). L'origine des colonnes vient du lineage, qui la calcule (`docs/lineage.md`).

```bash
uv run vivia-retrodoc select -n 200       # selection.json : tables lues par le plus de flux
uv run vivia-retrodoc run -j 2            # documente la selection (ou : run SDETRG.P_TIERS)
```

- Noms des vues du framework : `src/vivia/retrodoc/sql.py`. Prompts : `prompts/*.j2`.
- LLM : `RETRODOC_MODEL` (`modele@endpoint`, defaut `qwen3.6:35b@local`, l'Ollama
  `http://localhost:11434/v1`), lu par `vivia.settings`. Avec
  Ollama, fixer `OLLAMA_CONTEXT_LENGTH` (ex. 131072) et `OLLAMA_NUM_PARALLEL` >= `-j`.
- Glossaire : le glossaire central `src/vivia/oracle/glossary.json`, celui du tool
  `lookup_glossary`. Seuls les segments du nom de la table et de ses colonnes sont donnes au LLM ;
  ceux qu'il ne definit pas sortent dans `termes_non_resolus` (a completer dans le glossaire).
- Corrections humaines : `overrides/SCHEMA.TABLE.json`, fusionne par-dessus le resultat.
- Le LLM n'est rappele que si le SQL, le schema, les sources ou le glossaire changent.

### Graphe colonne et couverture du lignage

Deux commandes, en lecture seule :

```sh
uv run vivia-lineage-build -j 8      # analyse tout, ecrit report.jsonl et edges.csv (le long)
uv run vivia-lineage-coverage        # lit report.jsonl : resume, colonnes.csv, trac_ecarts.csv...
```

`vivia-lineage-build` (`lineage/build.py`) analyse **toutes** les operations de
`V_M_OPERATION_ALL` et **toutes les vues** des schemas zone + type (`ALL_VIEWS.TEXT`, lu comme
`CREATE VIEW <vue> AS ...`) avec le dictionnaire `ALL_TAB_COLUMNS` (qui developpe les `*` et nomme
les colonnes d'un `INSERT` sans liste). Une ligne JSON par operation (statut, aretes du graphe,
colonnes ecrites sans source avec leur expression, tables supposees avec leurs candidats) dans
`artifacts/lineage/report.jsonl`.

Les noms sans schema sont resolus comme Oracle : dans le schema ou s'execute le SQL (celui de la
vue ; pour une operation, le `*INT` de la zone de sa cible, une operation de
`DMDINT.V_M_OPERATION` s'executant dans DMDINT). La cible est `TARGET_SCHEMA.TARGET_TABLE` quand
`TARGET_SCHEMA` est un vrai schema (pas un gabarit), et la table ecrite qui porte son nom est
elle. Sinon, la table est **supposee** : candidats de la zone de l'operation d'abord, puis l'ordre
de recherche ci-dessous ; la table retenue et ses candidats sont gardes, jusque dans
`colonnes.csv`.

`vivia-lineage-coverage` (`lineage/coverage.py`) mesure ce rapport et le resume : operations analysees, en erreur, en timeout ou
non analysables (PL/SQL, `INSERT ALL`, `WITH FUNCTION`) ; part des colonnes cibles avec une
source, derriere un `*` non developpe, ou sans source (constante, `COUNT(*)` ou echec), d'abord
par operation (une table ecrite par n operations compte n fois, et une colonne qu'une autre
operation ecrit y est sans source), puis par table sur tout le graphe (chaque colonne une fois) ;
temps par operation ; raccordement du graphe (tables lues qu'une operation ou une vue alimente,
les plus lues que rien n'ecrit hors SDATRG/SDAINT : chaines coupees, et part des liens issus
des vues, les seuls qu'`ALL_DEPENDENCIES` puisse voir) ; tables lues absentes du
dictionnaire ; ecarts avec `V_M_TRAC_DATA`, par cible (toutes ses operations ensemble) et
dans les deux sens ; tables lues par chaque vue selon le
lignage et selon `ALL_DEPENDENCIES` (synonymes resolus) : celles du dictionnaire seul sont
ratees par le parseur. Un run complet de `vivia-lineage-build` (sans chaine ni `-n`)
ecrit le graphe colonne `artifacts/lineage/edges.csv` (`source,target,chain,flow,operation_nr`,
noms qualifies `SCHEMA.TABLE.COLONNE` par le dictionnaire) lu par `trace_column` et
`find_impacts`. Chaque vue d'interface (`SDEINT.V_T`, `V_T$C`, `$V`, `$CV`, dont le texte lit la
table de meme nom commun) y est repliee sur sa table (`fold_views`) : ce qui la lit lit
`SDETRG.T`, ses filtres passent a ses lecteurs, et une vue que rien ne lit disparait. Les autres
vues restent des noeuds ; `report.jsonl` garde toutes les vues, pour la couverture. Hors d'un
`*INT`, une variante `T$C`, `T$V` ou `T$CV` d'une table qui existe aussi sans suffixe dans le meme
schema (`SDATRG.T` et `SDATRG.T$V`) porte le nom de la table dans `report.jsonl` comme dans
`edges.csv` (`same_tables`, apres l'analyse, qui lit la variante avec ses propres colonnes) ; un
lien de la table vers sa variante disparait.
Le rapport est ecrit au fil de l'eau : `vivia-lineage-build --resume` reprend apres un arret : il saute les operations reussies et refait celles en erreur
(utile apres une correction du parseur) ou ecrites dans un format plus ancien. Une operation
sans table cible est analysee si c'est un `INSERT`/`MERGE`, sinon marquee `sans_cible`. Les blocs
PL/SQL (`BEGIN`/`DECLARE`, meme precedes d'un commentaire ou d'un label `<<x>>`) sont marques
`non_analysable:plsql`. Un template qui nomme un schema ou une table du dictionnaire
(`#DMDTRG#.#T#`) est lu comme ce nom, pour retrouver ses colonnes. Une table nommee sans schema (ou derriere un
`#SCH#` non resolu), absente du schema d'execution, est supposee dans cet ordre, la zone de
l'operation d'abord : un `*TRG` qui la porte ; pour une source, la vue `V_<table>`, puis
`V_<table>$C`, `$V`, `$CV` d'un `*INT` ; sinon tout schema qui la porte (ex. SDESTG et DMDSTG).
Une table sans droit pour le compte (`SDETRG.T`) mais lue par une vue d'interface visible
(`SDEINT.V_T$C`) entre au dictionnaire avec les colonnes de la vue, `V_T` d'abord
(`add_hidden_tables`, sur toutes les vues, meme pour un run partiel) : son nom reste `SDETRG.T`,
lue par la table ou par la vue. Une source qualifiee absente du dictionnaire et qu'aucune vue ne
nomme est cherchee dans les memes vues du `*INT` de sa zone (`SDEINT`). Une colonne que sqlglot ne sait
pas suivre (`Could not find X` : branches d'un `UNION` qui ne la nomment pas pareil) est
`non_resolue`, sans faire echouer les autres colonnes de l'operation.

Options de `vivia-lineage-build` : chaines en arguments (`VUE` pour les vues), `-n` (nombre
d'operations), `-j` (processus), `--resume`. Un run partiel (chaines ou `-n`) refait ses
operations dans `report.jsonl` et garde les lignes des autres : la couverture lit toujours un
rapport entier. Il n'ecrit pas `edges.csv`. Avec `--resume`, il ne refait que ses erreurs.
Chaque operation est limitee a 60 s (Unix). Sorties de
`vivia-lineage-coverage` dans `artifacts/lineage_coverage/` : `preflight.txt` (forme des cibles,
types d'instruction, formes non reconnues, ecrit avant de lire le rapport), `colonnes.csv`
(`table,colonne,etat,detail,chaine,rupture,suppose,candidats` : chaque colonne des tables ecrites,
une fois. `etat` : `source`, `auto_alimentee` (sa seule source est elle-meme, T.A <- T.A ;
detail : les operations non analysees de la table), `source_partielle` (une source, mais une operation de sa table n'est
pas analysee et l'ecrit peut-etre aussi), ou la premiere raison sans source qui s'applique :
`derriere_etoile` (detail : la table du `*` hors dictionnaire), `constante` (l'expression),
`non_resolue` (l'expression et l'operation), `echec` (les operations de la table non analysees et
leur statut), `non_ecrite` (aucune operation analysee ne l'ecrit : DEFAULT ou NULL). `chaine` :
`complete` si, en remontant les liens de valeur, chaque branche arrive en SDATRG ou SDAINT (la
donnee brute) ou sur une constante, sinon `coupee` et `rupture` dit ou et pourquoi : toute autre
table lue que rien n'ecrit, STG compris, coupe la chaine. `chaine_filtres`, `rupture_filtres` :
pareil en remontant aussi les colonnes qui choisissent les lignes de chaque table du chemin ; une
colonne de filtre que le parseur ne suit pas coupe la chaine (`filtre non suivi`).
`suppose` : `non`, `seul_candidat` (un nom absent du schema d'execution, porte par une seule
table) ou `oui` (une table choisie parmi plusieurs) sur toute la chaine ; `candidats` les liste),
`trac_ecarts.csv` (`chaine,cible,ecart,table,detail`, toutes les cibles : `ok`, `lue_non_declaree`,
`declaree_non_lue` (detail : operations de la cible non analysees, qui la lisent peut-etre),
`cible_absente_de_trac`, `cible_sans_operation` ; les vues n'y sont pas, les tables STG si),
`chaines_etl.csv` (une ligne par chaine ETL, sur les colonnes des tables qu'elle ecrit :
operations et operations non analysees, `avec_origine` (source ou constante), `source_partielle`,
`filtres_non_suivis`, `complete` (chaine propre : remontee jusqu'aux tables qu'elle lit sans les
ecrire), `bout_en_bout` (jusqu'en SDATRG/SDAINT), chacun aussi filtres compris (`_filtres`),
`ruptures_internes`, `coupee_par` (chaines ETL ou casse le bout en bout, `VUE` ou `hors corpus`),
`amont` (chaines ETL lues, a travers les vues) et `entrees_orphelines` (tables lues que rien
n'ecrit, hors SDATRG/SDAINT)), `summary.txt` (un extrait du SQL par erreur frequente, colonnes
techniques `DL_` a part, chaines completes par zone, DMD d'abord, filtres compris, ruptures et
suppositions qui touchent le plus de colonnes, chaines ETL ou elles se trouvent, les 15 chaines
ETL qui ont le plus de colonnes coupees, evolution depuis le run precedent), `metrics.json`
(chiffres de tete,
compares au run suivant), `failures/` (un `.sql` par mode d'echec) et `sample/` (10 operations a
relire, aretes calculees face aux sources de `V_M_TRAC_DATA`, suppositions).

## Tests

```sh
make test         # tous les tests, sans appel LLM, sans conteneur, sans reseau
make lint         # ruff check (annotations de type obligatoires) + format
uv run pyright    # 0 erreur attendue
```

Les tests Oracle se sautent sans la base de test (`docker/oracle-test`).
`tests/test_tools_architecture.py` verifie les regles d'ecriture des outils (`CLAUDE.md`).
