# Migrer Open WebUI vers 0.13.5

Pour une instance dont les donnees viennent d'une version anterieure (0.10, `main`...). On teste
d'abord la migration sur une copie des donnees (service `open-webui-test` de `compose.yaml`),
puis on migre la prod. Tout se lance depuis la racine du depot ; les commandes marchent en bash
et en PowerShell.

Les donnees sont dans le volume `vivia_open-webui` (`/app/backend/data`) : `webui.db` (comptes et
mots de passe chiffres, groupes, chats, notes, dossiers, feedbacks, espace de travail),
`uploads/` et `vector_db/` (index des knowledge). Au premier demarrage, la 0.13.5 migre la base
et convertit l'historique des chats (un enregistrement par message). La base migree ne revient
pas en arriere : seule la sauvegarde de l'etape 4 le permet. `WEBUI_SECRET_KEY` (`.env`) reste la
meme, sinon toutes les sessions sont invalidees.

**Tant que l'etape 4 n'est pas lancee, pas de `docker compose up -d` sans nom de service** : il
recree `open-webui` avec l'image 0.13.5 de `compose.yaml`, donc migre la prod.
`docker compose stop open-webui` et `start open-webui` gardent le conteneur et son image.

## 1. Version en place

```sh
docker compose images open-webui
docker tag <IMAGE ID> open-webui:avant-0.13.5
```

Deja en 0.13.5 : rien a migrer. Sinon, le tag garde l'image actuelle pour le retour arriere,
meme si elle venait de `main`, qui pointe aujourd'hui sur une autre version.

## 2. Lancer le test

```sh
docker compose stop open-webui
docker compose up -d open-webui-test
docker compose start open-webui
```

`open-webui-test-seed` copie le volume de prod dans `open-webui-test` (une seule fois, tant que
celui-ci est vide), puis `open-webui-test` demarre en 0.13.5 sur cette copie et la migre. La prod
est arretee le temps de la copie, pour une base SQLite coherente, et seulement lue. Nommer le
service suffit : le profil `test` s'active seul, et `docker compose up -d` sans nom de service ne
demarre jamais le test.

## 3. Verifier le test

`docker compose logs -f open-webui-test` jusqu'a la fin des migrations : la conversion de
l'historique peut etre longue, et reprend ou elle s'est arretee si elle est interrompue. Puis
<http://localhost:3001> (loopback ; serveur distant : `ssh -L 3001:localhost:3001 <serveur>`) :

- connexion avec quelques comptes, dont un absent de `vivia.users.toml` ;
- les anciens chats s'ouvrent, les longs compris ;
- modeles, prompts, skills et knowledge du groupe `osiria` presents ;
- la configuration passe : `url = "http://localhost:3001"` dans `[openwebui]` de `vivia.toml`,
  `uv run --env-file .env --group ops vivia-configure`, puis remettre l'URL. Surveiller les membres retires des groupes (comptes non
  declares dans `vivia.users.toml`), les modeles du workspace desactives
  (`only_declared_models`) et les ecarts de droits signales.

Les traces du test arrivent dans le projet Phoenix de la prod (valve `project_name` des fonctions
Phoenix, a changer sur le test si besoin).

Recommencer de zero, ou supprimer le test une fois valide :

```sh
docker compose rm -sf open-webui-test open-webui-test-seed
docker volume rm vivia_open-webui-test
```

Jamais `docker compose down -v` : il supprime aussi les volumes de prod (`open-webui`, `ollama`,
`phoenix`).

## 4. Migrer la prod

Le test d'abord supprime (commandes ci-dessus) : son conteneur de copie monte le volume de prod
et empecherait le retour arriere. Puis :

```sh
docker compose stop open-webui
docker cp vivia-open-webui-1:/app/backend/data ../owui-backup
docker compose up --build -d
docker compose logs -f open-webui
uv run --env-file .env --group ops vivia-configure
```

`../owui-backup` est hors du depot (mots de passe chiffres, chats) et ne doit pas exister avant
la copie. `vivia-open-webui-1` est le nom donne par `docker compose ps -a open-webui`. Pendant
une longue migration, le conteneur peut passer `unhealthy` apres les 120 s du `start_period` :
sans consequence, aucun service n'attend sa sante.

## 5. Retour arriere

```sh
docker compose rm -sf open-webui
docker volume rm vivia_open-webui
```

Dans `compose.yaml`, service `open-webui` : `image: open-webui:avant-0.13.5`. Puis :

```sh
docker compose create open-webui
docker cp ../owui-backup/. vivia-open-webui-1:/app/backend/data
docker compose start open-webui
```

Le volume repart vide, donc identique a la sauvegarde. `vivia-configure` ne vise plus que la
0.13.5 (commit `af411e9`) : ne pas le relancer sur l'ancienne version.

## Pourquoi pas les exports de l'interface

Admin > Reglages > Base de donnees ne suffit pas a migrer des comptes :

- « Exporter les utilisateurs » : CSV `id,name,email,role`, sans mots de passe, et pas au format
  de l'import (`Name,Email,Password,Role`) ;
- « Exporter tous les chats » : un import se fait dans le compte de celui qui importe, les chats
  ne reviennent pas a leurs auteurs ;
- « Telecharger la base » : `webui.db` seul, sans `uploads/` ni `vector_db/` ;
- « Exporter la config » : `vivia.toml` et `vivia-configure` la recreent deja.
