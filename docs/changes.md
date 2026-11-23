# Changements de la session — 22/11/2026

Déjà commité dans `98bb151` : ménage des tools explore, déplacement `tools/text_to_sql/`,
glossaire JSON, `oracle/framework.py`, suppression de `operations.py`.
Ce document couvre **ce qui n'est pas encore commité**.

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
- **`sample/`** : `--sample N` (10 par défaut) écrit un `.md` par opération avec les arêtes colonne calculées **en face** des sources déclarées dans TRAC_DATA → vérifie que le lineage est *juste*, pas seulement *présent*.
- Le résumé chiffre désormais : `erreurs d'analyse portant une forme non reconnue : N/M`.

```sh
uv run --env-file .env vivia-lineage-coverage --preflight      # 30 s, aucune analyse
uv run --env-file .env vivia-lineage-coverage -j 8 -t 60       # run complet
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
uv run vivia-eval run    # lance l'expérience (--model, --dataset, --config)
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
3. `uv run --env-file .env vivia-lineage-coverage --preflight` → lire `target_table` et le type d'instruction.
4. Run complet, puis me passer la main sur `failures/`.
5. `uv run vivia-eval push && uv run vivia-eval run` quand la stack tourne.

## 6. Reste à faire (hors de cette session)

- Refactor d'architecture validé mais **non commencé** : `format.py` et `glossary.py` sortent d'`oracle/`, `framework.py` devient `vivia/framework.py`, `format` éclate en `tools/<mcp>/format.py`. Déplacement pur, zéro changement de comportement.
- Roadmap complète : `docs/roadmap.md`.
- Clé OpenRouter en clair dans `.env` et exposée en sortie de commande : à révoquer.
