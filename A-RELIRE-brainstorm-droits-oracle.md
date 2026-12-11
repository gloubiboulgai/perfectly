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

Toutes les options sauf la 1 en ont besoin.

```mermaid
sequenceDiagram
    actor U as Alice
    participant W as Open WebUI
    participant M as Serveur MCP (mcp-ha)
    participant O as Oracle HA
    U->>W: question (connectée à Open WebUI)
    W->>M: appel d'outil, Authorization Bearer = jeton de session
    M->>W: GET /api/v1/auths/ avec le même jeton
    W-->>M: email d'Alice
    Note over M: email → compte Oracle (vivia.users.toml)<br/>inconnu → refus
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

- **Pour** : aucun mot de passe en jeu, le jeton existe déjà.
- **Pour** : pas besoin de partager `WEBUI_SECRET_KEY` avec le MCP, Open WebUI valide son jeton.
- **Pour** : une contextvar lue par `client.connection()` : les outils ne changent pas.
- **Attention** : pas de correspondance email → compte : refus, jamais de repli sur le compte de service.
- **Attention** : un appel HTTP par outil : garder le résultat quelques minutes par jeton.
- **Attention** : bench, rétro-doc et `vivia-lineage-build` tournent sans HTTP : compte de service.
- **À vérifier** : la 0.13.5 propose-t-elle `auth_type = "session"` pour une connexion `mcp` ?
- **À vérifier** : le jeton suit-il dans les appels des sous-agents ?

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
