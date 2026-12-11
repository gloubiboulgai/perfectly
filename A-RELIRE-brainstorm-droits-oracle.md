# À relire : droits Oracle granulaires pour vivia

Brainstorm du 2026-12-11. Rien n'est décidé ni implémenté ici.

## Le problème

- Un compte Oracle de service par conteneur (`mcp-ha`, `mcp-ai`), lu dans `ORACLE_*`.
- Open WebUI appelle les serveurs MCP avec `auth_type = "none"` : le MCP ne sait pas qui appelle.
- Chaque utilisateur voit donc tout ce que voit le compte de service.
- But : que chacun ne voie que ce qu'il a le droit de voir dans Oracle.

## Huit options

| | Option | En une ligne |
|---|---|---|
| 1 | Statu quo + audit | Compte de service, `client_identifier = email` : tracé, pas restreint |
| 2 | Compte par groupe | Un compte Oracle par groupe Open WebUI |
| 3 | Liste d'objets dans le MCP | Tables autorisées par groupe, vérifiées par sqlglot |
| 4 | VPD / RAS | Un compte, Oracle filtre les lignes selon l'utilisateur |
| 5 | Compte miroir | Un compte par personne, droits recopiés par un job |
| 6 | Identifiants dans Open WebUI | La personne saisit son mot de passe Oracle |
| 7 | **Proxy authentication** | `VIVIA_PROXY[ALICE]` : la session est celle d'Alice |
| 8 | Jeton SSO | Le jeton Entra ID / OCI IAM va jusqu'à Oracle |

## Choisir

```mermaid
flowchart TD
    Q0{"Restreindre ce que<br/>voit chacun ?"} -->|non| O1["1 · Statu quo + audit"]
    Q0 -->|oui| Q1{"Filtrer par ligne ?<br/>(agence, entité…)"}
    Q1 -->|oui| O4["4 · VPD / RAS"]
    Q1 -->|non| Q2{"Chaque utilisateur a un<br/>compte Oracle perso<br/>sur HA et AI ?"}
    Q2 -->|non| O2["2 · Compte par groupe"]
    Q2 -->|oui| Q3{"Base et Open WebUI<br/>intégrés au SSO ?"}
    Q3 -->|non| O7["7 · Proxy authentication"]
    Q3 -->|oui| O8["8 · Jeton SSO"]
    O3["3 · Liste d'objets dans le MCP"] -.->|complément| O2
    O3 -.->|complément| O7
    R["5 · Compte miroir<br/>6 · Identifiants dans Open WebUI"] -.->|remplacés par| O7

    classDef reco stroke:#2e7d32,stroke-width:3px
    classDef rejet stroke:#c62828,stroke-dasharray:5 5
    class O7 reco
    class R rejet
```

L'option 1 (audit) s'ajoute à toutes les autres. Les options 2 et 7 se combinent : proxy pour qui
a un compte Oracle, compte de groupe pour les métiers qui n'en ont pas.

## Transmettre l'identité d'Open WebUI au serveur MCP

Toutes les options sauf la 1 en ont besoin. Ce qu'Open WebUI 0.13.5 sait envoyer à un serveur
MCP (lu dans son code : une seule fonction, commune aux serveurs MCP et OpenAPI) :

| Mécanisme | Le serveur MCP reçoit | Attention |
|---|---|---|
| `auth_type = "session"` | Le jeton de session complet de l'utilisateur | Agit dans Open WebUI au nom de l'utilisateur ; 4 semaines par défaut |
| `ENABLE_FORWARD_USER_INFO_HEADERS` + `FORWARD_USER_INFO_HEADER_JWT_SECRET` | Un JWT signé, 5 minutes (email, nom, rôle) | Réglage global : part aussi vers OpenRouter et Ollama |
| **`headers` de la connexion (`{{USER_EMAIL}}`) + `auth_type = "bearer"`** | **L'email et une clé partagée** | **Seul le MCP le reçoit ; clé en clair dans `webui.db`** |
| `auth_type = "oauth_2.1"` | Un jeton obtenu sur une page de login du MCP | Le MCP devrait garder les mots de passe Oracle |

```mermaid
sequenceDiagram
    actor U as Alice
    participant W as Open WebUI
    participant M as Serveur MCP (mcp-ha)
    participant O as Oracle HA
    U->>W: question (connectée à Open WebUI)
    W->>M: appel d'outil, Bearer = clé partagée, X-Vivia-User = email
    Note over M: clé juste ? sinon 401<br/>email → compte Oracle, inconnu → refus
    alt 7 · Proxy
        M->>O: connect VIVIA_PROXY[ALICE]
    else 2 · Compte par groupe
        M->>O: connect VIVIA_FINANCE
    else 1, 3, 4 · Compte partagé
        M->>O: connect VIVIA, client_identifier = email
    end
    O-->>M: lignes, selon les droits de la session
    M-->>W: texte ou Display
    W-->>U: réponse
```

- **Retenu** : en-tête `{{USER_EMAIL}}` + clé partagée, sur la seule connexion MCP.
- **Pour** : rien ne part chez OpenRouter ; le MCP ne détient aucun jeton Open WebUI.
- **Pour** : marche dans les sous-agents : Open WebUI y connaît toujours l'utilisateur.
- **Pour** : une contextvar lue par `client.connection()` : les outils ne changent pas.
- **Attention** : la clé et le réseau sont la seule preuve : réseau Docker réservé à open-webui et aux MCP.
- **Attention** : pas de correspondance email → compte : refus, jamais de repli sur le compte de service.
- **Attention** : bench, rétro-doc et `vivia-lineage-build` tournent sans HTTP : compte de service.
- **À faire** : `make configure` prend la clé dans Vault, jamais dans `vivia.toml`.

## Options à compte partagé (1 à 4)

```mermaid
flowchart TB
    subgraph S4["4 · VPD / RAS"]
        A4["MCP"] -->|"VIVIA<br/>client_identifier = email"| P4["politique VPD<br/>WHERE agence = …"]
        P4 --> B4[("Oracle")]
    end
    subgraph S3["3 · Liste d'objets"]
        A3["MCP<br/>tables de la requête<br/>dans la liste du groupe ?"] -->|"oui : VIVIA"| B3[("Oracle")]
        A3 -->|non| R3["refus"]
    end
    subgraph S2["2 · Compte par groupe"]
        A2["MCP"] -->|"finance → VIVIA_FINANCE"| B2[("Oracle")]
        A2 -->|"risque → VIVIA_RISQUE"| B2
    end
    subgraph S1["1 · Statu quo + audit"]
        A1["MCP"] -->|"VIVIA<br/>client_identifier = email"| B1[("Oracle")]
    end
```

### 1. Statu quo + audit

- **Pour** : une ligne de code (`conn.client_identifier = email`).
- **Pour** : audit Oracle par personne, tout de suite.
- **Pour** : se combine avec toutes les autres options : à faire de toute façon.
- **Contre** : aucune restriction, chacun voit tout ce que voit le compte de service.
- **Attention** : demande quand même de transmettre l'identité (voir plus haut).
- **Attention** : déclaratif : Oracle croit le MCP sur parole.
- **À vérifier** : une politique d'audit couvre-t-elle les `SELECT` du compte de service ?

### 2. Compte par groupe

- **Pour** : marche sans compte Oracle personnel (les métiers).
- **Pour** : peu de comptes, un par équipe.
- **Pour** : le MCP choisit le compte, les outils ne changent pas.
- **Contre** : droits par équipe, pas par personne.
- **Contre** : droits définis deux fois (groupes Open WebUI et grants Oracle), à garder alignés.
- **Contre** : un mot de passe de service par groupe dans `.env`.
- **Attention** : un utilisateur dans deux groupes : quel compte ? Règle à fixer, ou refus.
- **Attention** : `vivia.users.toml` devient un fichier de sécurité : un groupe donné = un accès Oracle.
- **À vérifier** : qui crée et maintient ces comptes côté DBA ?

### 3. Liste d'objets dans le MCP

- **Pour** : pas besoin du DBA.
- **Pour** : se greffe sur le guard existant (sqlglot sait lister les tables d'une requête).
- **Pour** : déclaratif et versionné dans `vivia.toml`.
- **Contre** : contournable : vues, synonymes, fonctions PL/SQL, dblinks.
- **Contre** : on réécrit la sécurité d'Oracle, en moins bien.
- **Contre** : à appliquer à chaque outil, pas seulement `run_select` (profil, valeurs distinctes…).
- **Attention** : le SQL vient d'un LLM : il trouvera les chemins détournés sans le vouloir.
- **Verdict** : en complément d'une autre option, jamais seule.

### 4. VPD / RAS

- **Pour** : seule option qui filtre par ligne (agence, entité…).
- **Pour** : un seul compte technique.
- **Pour** : appliqué par Oracle, aucun SQL ne le contourne.
- **Contre** : une politique à écrire et maintenir par table.
- **Contre** : droits redéfinis dans Oracle, à côté des grants existants.
- **Contre** : droits DBA (`DBMS_RLS`) et Enterprise Edition.
- **Attention** : repose sur le `client_identifier` posé par le MCP : la confiance est dans le MCP.
- **Attention** : un prédicat ajouté à chaque requête : performance des grosses tables.
- **À vérifier** : le besoin de filtrage par ligne existe-t-il vraiment ?

## Options avec les droits de la personne (5 à 8)

```mermaid
flowchart TB
    subgraph S8["8 · Jeton SSO"]
        I8["Entra ID / OCI IAM"] -->|"jeton d'Alice"| W8["Open WebUI (OIDC)"]
        W8 -->|jeton| A8["MCP"]
        A8 -->|access_token| O8[("Oracle<br/>utilisateur global")]
    end
    subgraph S7["7 · Proxy"]
        D7["DBA : ALTER USER ALICE<br/>GRANT CONNECT THROUGH<br/>VIVIA_PROXY"] -.-> O7
        A7["MCP"] -->|"VIVIA_PROXY[ALICE]<br/>mot de passe du proxy"| O7[("Oracle<br/>session = ALICE")]
    end
    subgraph S6["6 · Mot de passe saisi"]
        W6["Open WebUI<br/>stocke le mot de passe<br/>d'Alice"] -->|transmet| A6["MCP"]
        A6 -->|"ALICE<br/>mot de passe d'Alice"| O6[("Oracle")]
    end
    subgraph S5["5 · Compte miroir"]
        J5["job de synchro<br/>(droits quasi-DBA)"] -->|"recopie les grants<br/>d'ALICE"| M5[("Oracle<br/>ALICE_VIVIA")]
        A5["MCP"] -->|"ALICE_VIVIA<br/>mot de passe du miroir"| M5
    end
```

### 5. Compte miroir

- **Pour** : pas d'identifiants personnels.
- **Pour** : droits proches de ceux de la personne.
- **Contre** : synchro à écrire : rôles, grants directs, grants de colonnes, VPD.
- **Contre** : les droits dérivent entre deux synchros.
- **Contre** : le job de synchro a des droits quasi-DBA : le plus gros risque du système.
- **Contre** : un compte et un mot de passe par personne.
- **Contre** : une politique qui teste `USER = 'ALICE'` ne s'applique pas au miroir.
- **Contre** : l'audit enregistre le miroir, pas la personne.
- **Verdict** : le proxy (7) fait la même chose, nativement.

### 6. Identifiants dans Open WebUI

- **Pour** : les vrais droits de la personne, sans DBA.
- **Contre** : Open WebUI devient un coffre à mots de passe (`webui.db`).
- **Contre** : chaque changement de mot de passe casse l'accès.
- **Contre** : un mot de passe tapé dans le chat part au LLM et dans Phoenix.
- **Contre** : tout à développer : saisie, stockage chiffré, transmission au MCP.
- **Attention** : impossible si les comptes Oracle sont en Kerberos / SSO, sans mot de passe.
- **Attention** : sans doute contraire à la politique de sécurité (CLG).
- **Verdict** : à écarter.

### 7. Proxy authentication (recommandée)

- **Pour** : la session est celle de la personne : ses droits exacts, toujours à jour.
- **Pour** : un seul secret, celui du proxy ; aucun mot de passe personnel.
- **Pour** : les vues `ALL_*` sont filtrées d'office : les outils ne changent pas.
- **Pour** : l'audit Oracle porte les deux noms (`PROXY_USER` et la personne).
- **Pour** : le DBA active et retire l'accès personne par personne.
- **Contre** : chaque utilisateur doit avoir un compte Oracle, sur HA et sur AI.
- **Contre** : un `GRANT CONNECT THROUGH` par personne et par base.
- **Attention** : le compte de la personne peut écrire : guard + rollback + `SET TRANSACTION READ ONLY`.
- **Attention** : `WITH ROLE` limite les rôles activés, pas les grants directs.
- **À vérifier** : accord de CLG ; proxy en mode thin contre `docker/oracle-test`.

### 8. Jeton SSO

- **Pour** : la vraie identité de bout en bout, sans mot de passe.
- **Pour** : droits et départs gérés dans l'annuaire.
- **Pour** : supporté par `python-oracledb` (`access_token`).
- **Contre** : Open WebUI passe en SSO : fin des comptes de `vivia.users.toml`.
- **Contre** : la base doit être configurée pour l'IAM (utilisateurs globaux, correspondances).
- **Contre** : échange de jeton (on-behalf-of) et expiration en cours de chat à gérer.
- **Attention** : dépend entièrement de l'infra et d'autres équipes.
- **À vérifier** : la base est-elle déjà intégrée à Entra ID ou OCI IAM ?

## Périmètre : données seulement, ou métadonnées aussi ?

```mermaid
flowchart LR
    subgraph F["Fichiers précalculés"]
        T8["trace_column · find_impacts<br/>get_code_dependencies"]
        T9["find_operations · find_tables<br/>describe_operation"]
        T10["lookup_glossary"]
    end
    subgraph S["Compte de service"]
        T5["describe_table : colonnes, clés"]
        T6["search_objects<br/>get_dependencies"]
        T7["get_operation · list_operations<br/>search_sql"]
    end
    subgraph P["Compte de la personne"]
        T1["run_select"]
        T2["list_distinct_values"]
        T3["check_grain"]
        T4["describe_table : profil"]
    end
    P --> D[("Lignes des tables")]
    S --> M[("Dictionnaire ALL_*<br/>vues du framework SQMINT")]
    F --> A[["artifacts/lineage<br/>artifacts/documentation<br/>glossary.json<br/>(construits avec le compte HA)"]]
```

- **Données seulement** : seuls les outils qui lisent des lignes passent par le compte de la personne.
- **Pour** : quatre outils touchés ; lignage et doc précalculés restent valables.
- **Pour** : la personne n'a pas besoin de lire les vues du framework (`SQMINT`).
- **Contre** : chacun voit la structure, le code et le lignage de tout le DWH.
- **Attention** : le SQL des opérations (`V_M_OPERATION_ALL`) nomme toutes les tables.
- **Métadonnées aussi** : tous les outils sur le compte de la personne.
- **Contre** : lignage et doc à filtrer à chaque appel selon ce que la personne voit (`ALL_OBJECTS`).
- **Contre** : la personne doit lire les vues du framework, sinon les outils de code cassent.

## Pièges, quelle que soit l'option

- **Cache du profil** : `oracle/profile.py:89` (`lru_cache`) sert à Bob un profil calculé pour Alice.
- **Cache des colonnes du framework** : `oracle/framework.py:49`, sans risque si ces vues sont lisibles par tous.
- **Artefacts précalculés** : lignage et doc construits avec le compte de service HA, visibles par tous.
- **Phoenix** : trace les messages, résultats d'outils compris : il voit les données de tous.
- **Chats partagés** : un chat partagé montre ses résultats à qui n'a pas les droits.
- **Deux bases** : HA et AI ont chacune leurs comptes et leurs grants.
- **Écriture** : dès qu'on quitte le compte de service en lecture seule, le guard redevient la seule barrière côté code.

## Synthèse

| | Option | Granularité | Besoin du DBA | Compte Oracle perso | Effort | Verdict |
|---|---|---|---|---|---|---|
| 1 | Statu quo + audit | aucune | politique d'audit | non | très faible | à faire de toute façon |
| 2 | Compte par groupe | équipe | un compte par groupe | non | faible | repli pour les métiers |
| 3 | Liste d'objets | table, contournable | non | non | moyen | complément seulement |
| 4 | VPD / RAS | ligne | beaucoup | non | élevé | si besoin par ligne |
| 5 | Compte miroir | personne, avec dérive | job quasi-DBA | non | élevé | non : prendre 7 |
| 6 | Identifiants dans Open WebUI | personne | non | oui | moyen | à écarter |
| 7 | **Proxy authentication** | personne | un grant par personne | oui | moyen | **recommandée** |
| 8 | Jeton SSO | personne | IAM + utilisateurs globaux | oui (global) | très élevé | cible à long terme |

## Questions ouvertes

1. Tous les utilisateurs ont-ils un compte Oracle personnel, sur HA et sur AI ?
2. Protège-t-on les données seulement, ou aussi les métadonnées ?
3. CLG accepte-t-il les `GRANT CONNECT THROUGH` ?
4. Y a-t-il un vrai besoin de filtrage par ligne ?
5. La base et l'entreprise sont-elles déjà sur Entra ID ou OCI IAM ?

## La solution recommandée en détail (option 7)

Proxy authentication, identité transmise par en-tête et clé partagée, mot de passe du proxy dans
Vault. Décrit pour `mcp-ha` ; `mcp-ai` est identique, avec son propre compte proxy et ses secrets.

### Vue d'ensemble : qui parle à qui, qui détient quoi

```mermaid
flowchart LR
    A["Navigateur d'Alice"] -->|"HTTPS :3000<br/>cookie de session"| W
    subgraph H["Hôte Docker"]
        W["open-webui<br/>webui.db : clé MCP (en clair)"]
        OL["ollama"]
        PH["phoenix"]
        subgraph NM["réseau mcp"]
            M["mcp-ha<br/>middleware : clé, email → compte<br/>contextvar, guard SQL"]
            AG["vault-agent-ha<br/>AppRole"]
            T[["tmpfs partagé<br/>proxy_password · mcp_key"]]
            U[["oracle-users.json<br/>email → compte, lecture seule"]]
        end
    end
    W -->|"messages + outils"| OL
    W -->|"messages + outils"| OR["OpenRouter"]
    W -->|"traces"| PH
    W -->|"POST /mcp tools/call<br/>Bearer clé · X-Vivia-User = email"| M
    AG -->|écrit| T
    T -->|lu à chaque connexion| M
    U --> M
    AG -->|"HTTPS : static-creds, kv"| V[("Vault")]
    V -.->|"ALTER USER vivia_proxy<br/>toutes les 24 h"| O
    M -->|"VIVIA_PROXY[ALICE]<br/>+ client_identifier"| O[("Oracle HA<br/>PROXY_USERS · trigger de logon<br/>audit unifié")]
```

### Un appel d'outil, pas à pas

```mermaid
sequenceDiagram
    autonumber
    actor A as Alice
    participant W as Open WebUI
    participant L as LLM
    participant M as Serveur MCP (mcp-ha)
    participant G as Vault Agent + tmpfs
    participant V as Vault
    participant O as Oracle HA

    rect rgba(128, 128, 128, 0.12)
        Note over V,O: En continu, hors de toute question
        V->>O: ALTER USER vivia_proxy IDENTIFIED BY nouveau (toutes les 24 h)
        G->>V: AppRole, lit static-creds/vivia-proxy-ha et kv/vivia/mcp-key
        V-->>G: mot de passe courant et clé, écrits dans le tmpfs
    end

    A->>W: question, cookie de session Open WebUI
    W->>W: valide le jeton, charge Alice (email, groupes, modèle autorisé)
    W->>L: messages + outils du modèle (server:mcp:vivia)
    L-->>W: appel d'outil run_select(sql)
    W->>M: POST /mcp tools/call<br/>Authorization Bearer = clé partagée<br/>X-Vivia-User = alice@banque
    M->>G: lit mcp_key
    M->>M: clé identique ? sinon 401
    M->>M: alice@banque → ALICE (oracle-users.json)<br/>inconnu → refus en texte
    M->>M: contextvar = ALICE, email
    M->>M: outil : ensure_single_select (sqlglot)<br/>refus si ce n'est pas un SELECT
    M->>G: lit proxy_password
    M->>O: connect VIVIA_PROXY[ALICE] + mot de passe du proxy
    O->>O: mot de passe de VIVIA_PROXY juste ?
    O->>O: PROXY_USERS : ALICE accepte VIVIA_PROXY ? sinon ORA-28150
    O->>O: session ALICE, rôles = liste WITH ROLE (dwh_lecture)
    O->>O: trigger de logon : IP du serveur MCP ? puis READ_ONLY = TRUE
    O-->>M: session ouverte
    M->>O: SELECT (client_identifier = alice@banque, call_timeout 30 s)
    O->>O: droits d'ALICE : grants, ALL_*, VPD éventuelle<br/>audit : ALICE via VIVIA_PROXY, alice@banque
    O-->>M: 500 lignes au plus
    M->>O: fermeture de la connexion, rollback implicite
    M-->>W: texte + meta Display
    W->>L: résultat de l'outil
    L-->>W: réponse
    W-->>A: réponse + tableau complet (app Display)
    Note over W,L: Phoenix trace les messages, résultats d'outils compris
```

- **Étapes 1 à 3** : Vault change seul le mot de passe du proxy ; le Vault Agent suit et réécrit le fichier.
- **Réseau mcp** : seuls open-webui, les serveurs MCP et leur Vault Agent y sont ; ni Ollama ni Phoenix.
- **Étapes 8 à 10** : la clé partagée prouve que l'appel vient d'Open WebUI ; elle seule autorise à croire l'email.
- **Étape 11** : la table email → compte vient de `oracle_user` dans `vivia.users.toml`, extraite par `make configure`, sans les mots de passe.
- **Étape 13** : le guard bloque tout ce qui n'est pas un `SELECT` avant d'ouvrir la moindre connexion.
- **Étapes 16 à 18** : trois contrôles d'Oracle : le mot de passe, l'autorisation du DBA, les rôles permis.
- **Étape 19** : sans trigger, le serveur MCP lance lui-même `ALTER SESSION SET READ_ONLY = TRUE`.
- **Étape 21** : `client_identifier` part avec la requête, sans aller-retour de plus.
- **Étape 24** : rien n'est jamais commité ; une écriture passée malgré tout est annulée.
- **Sous-agents** : même chemin, Open WebUI envoie le même en-tête.

### Ce qui peut échouer, et où

| Où | Cas | Ce que reçoit le modèle |
|---|---|---|
| Serveur MCP | Clé absente ou fausse | 401 : l'outil échoue, rien n'atteint Oracle |
| Serveur MCP | Email sans compte Oracle | « Compte Oracle non associé : demander l'accès à l'admin vivia » |
| Serveur MCP | SQL qui n'est pas un `SELECT` | « Rejeté : … » (comme aujourd'hui) |
| Oracle | Mot de passe tout juste changé (ORA-01017) | Rien : le MCP relit le fichier et réessaie une fois |
| Oracle | Alice non activée par le DBA (ORA-28150) | « Accès via vivia non activé : demander au DBA » |
| Oracle | Rôle hors de la liste `WITH ROLE` (ORA-28156) | « Rôle non autorisé via vivia » |
| Oracle | Connexion hors du serveur MCP | Refusée par le trigger de logon |
| Oracle | Table non lisible par Alice (ORA-00942, ORA-01031) | « Table inconnue ou sans droit de lecture » |
| Oracle | Écriture (ORA-28193) | « Session en lecture seule » |

### Qui détient quel secret

| Secret | Où il vit | Qui le lit | Changé |
|---|---|---|---|
| Mot de passe de `VIVIA_PROXY` (HA, AI) | Vault (static role), tmpfs du conteneur MCP | Vault Agent, serveur MCP | Toutes les 24 h, par Vault |
| Clé Open WebUI → MCP | Vault (KV), `webui.db` en clair, tmpfs MCP | Open WebUI, serveur MCP | À la main, puis `make configure` |
| `secret_id` AppRole (le premier secret) | Docker secret du Vault Agent | Vault Agent | Court, usage limité |
| Compte Oracle de Vault | Vault | Vault | Par Vault |
| `WEBUI_SECRET_KEY` | `.env` d'Open WebUI | Open WebUI | Existe déjà |
| Mots de passe Oracle des utilisateurs | **Nulle part chez nous** | — | — |

### Mise en place : qui fait quoi

```mermaid
flowchart TB
    subgraph NOUS["Nous (vivia)"]
        N1["vivia.users.toml :<br/>oracle_user = ALICE"]
        N2["make configure :<br/>connexion MCP bearer<br/>+ X-Vivia-User,<br/>oracle-users.json"]
        N3["compose : réseau mcp,<br/>Vault Agent, tmpfs"]
        N4["code : middleware,<br/>contextvar, connexion<br/>proxy, cache par compte"]
        W["Open WebUI"]
        M["Serveur MCP"]
        N1 --> N2 --> W
        N3 & N4 --> M
    end
    subgraph VA["Admin Vault"]
        V1["moteur database,<br/>plugin Oracle"]
        V2["static role vivia-proxy-ha,<br/>rotation 24 h"]
        V3["KV : clé<br/>Open WebUI → MCP"]
        V4["AppRole mcp-ha :<br/>lire ces deux secrets,<br/>rien d'autre"]
        VLT[("Vault")]
        V1 & V2 & V3 & V4 --> VLT
    end
    subgraph DBA["DBA (CLG)"]
        D1["CREATE USER vivia_proxy<br/>GRANT CREATE SESSION"]
        D2["par personne :<br/>ALTER USER alice<br/>GRANT CONNECT THROUGH<br/>vivia_proxy WITH ROLE<br/>dwh_lecture"]
        D3["trigger de logon :<br/>IP du serveur MCP,<br/>READ_ONLY"]
        D4["politique d'audit :<br/>sessions via VIVIA_PROXY"]
        D5["compte Oracle pour Vault :<br/>change le mot de passe<br/>de vivia_proxy"]
        O[("Oracle HA et AI")]
        D1 & D2 & D3 & D4 & D5 --> O
    end
```

### À vérifier avant de construire

- **HA et AI en 23ai ou plus** : sinon pas de session `READ_ONLY`.
- **Plugin Oracle de Vault** activé chez vous, et static roles autorisés.
- **Compte Oracle de Vault** : quel droit exact pour changer le mot de passe de `vivia_proxy` (à cadrer avec le DBA).
- **Grants directs** des utilisateurs à activer : les requêtes du DBA plus haut.
- **IP vue par Oracle** : celle de l'hôte Docker, à fixer dans le trigger.
- **Proxy en mode thin** de `python-oracledb` : à tester contre `docker/oracle-test`.
- **Nommage des comptes Oracle** : si c'est le login de l'annuaire, la table email → compte peut en être déduite.
