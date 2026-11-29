# Rétro-doc

## En bref

- **Quoi** : générer la doc des tables SDA/SDE du DWH : description, grain, clé primaire, sens et règle de calcul de chaque colonne.
- **Source principale** : le SQL des opérations ETL, ses commentaires et la description des opérations. Le dictionnaire Oracle est considéré comme vide.
- **Méthode** : le LLM lit chaque opération, puis rédige la doc de la table. Il n'emploie que des colonnes et des termes métier vus dans les opérations.
- **Glossaire** : un seul glossaire pour tout le projet (`src/vivia/oracle/glossary.json`, celui du tool `lookup_glossary`), appliqué par le code aux noms techniques que le LLM n'a pas expliqués.
- **Fiabilité** : chaque règle porte la liste des opérations d'où elle vient, ajoutée par le code, et une confiance (`basse`, `moyenne`, `haute`).
- **Points ouverts** : nombre de passes LLM par opération, seuil des opérations trop longues (section 3).

Commandes et options : [README](../README.md#retro-doc). Code : `src/vivia/retrodoc/`.

## 1. Besoin

**Sans grain, clé et règles de calcul, l'agent vivia écrit du SQL faux. Ces informations ne sont documentées nulle part, sauf dans le SQL de l'ETL.**

- Le dictionnaire Oracle (commentaires de tables et de colonnes) est vide à 99 % : on ne compte pas dessus.
- L'information utile est dans les opérations : expressions de calcul, commentaires du SQL, description de l'opération.
- Les noms techniques (tables, colonnes) sont souvent abrégés : il faut les relier à un sens métier.

## 2. Architecture

**Cinq étapes : faits (code), lecture de chaque opération (LLM), rédaction de la table (LLM), expansion des noms par le glossaire (code), assemblage (code).**

```mermaid
flowchart TD
  SQL["SQL des opérations<br/>commentaires, descriptions"] --> F
  ORA["Oracle<br/>colonnes, types, profil, 3 lignes"] --> F
  F["1. Faits (code)<br/>flux, opérations, candidats PK"] --> OP
  F -- "opération trop longue" --> MAN["Documentation à la main<br/>(seuil de taille)"]
  OP["2. Lecture de chaque opération (LLM)<br/>nom technique → sens métier<br/>règles de calcul, indices de clé"] --> T
  T["3. Rédaction de la table (LLM)<br/>description, grain, PK, colonnes"] --> G
  GL["Glossaire central<br/>oracle/glossary.json"] --> G
  G["4. Expansion des noms (code)<br/>préfixes, suffixes, glossaire"] --> D
  MAN --> OV
  OV["overrides/<br/>corrections manuelles"] --> D
  D["5. Doc de la table<br/>doc/SCHEMA.TABLE.json"]
```

### 1. Faits (code)

- Table : colonnes, types, profil sur échantillon (taux de nulls, cardinalité, 3 lignes). Commentaires Oracle ignorés.
- ETL : flux producteurs et consommateurs ; SQL et description de chaque opération, tables intermédiaires comprises.
- Candidats à la clé : colonnes sans null dont toutes les valeurs sont distinctes.
- Opération trop longue : sort du pipeline, documentation à la main dans `overrides/`.

### 2. Lecture de chaque opération (LLM, une passe par opération)

Entrée : SQL et description d'une opération. Sortie :

- nom technique → sens métier, seulement si un commentaire du SQL ou la description le donne ;
- règle de calcul de chaque colonne produite, en paraphrase du SQL ;
- indices de clé : `MERGE ON`, `GROUP BY`, `PARTITION BY` ;
- pour chaque élément : confiance (`basse`, `moyenne`, `haute`).

La preuve n'est pas demandée au LLM : le code sait quelle opération il a envoyée et l'attache à chaque élément (`flux`, `operation`).

### 3. Rédaction de la table (LLM)

Entrée : sorties de l'étape 2 et faits. Sortie : description, grain, clé primaire, colonnes.

- Clé : choisie parmi les candidats, d'après les indices de clé des opérations qui écrivent dans la table, le nom de la table et des colonnes, et les lignes d'exemple.
- Le LLM n'emploie que des colonnes et des termes vus dans les opérations ; sinon « non déterminé ».
- Contrôle (code) : les doublons de la clé choisie sont comptés sur toute la table ; zéro doublon donne `pk_verifiee` = oui.
- Preuve d'une colonne (code) : liste des opérations de l'étape 2 qui la décrivent. Chaque entrée donne les arguments de l'outil `get_operation`, pour relire le SQL source.

### 4. Expansion des noms (code)

Pour chaque nom que le LLM n'a pas expliqué : découpage des préfixes et suffixes (`V_F_`, `DL_`, `FK_`, `CD_`), recherche de chaque morceau dans le glossaire. Morceau introuvable : listé dans `termes_non_resolus`.

Le découpage et la recherche sont ceux de `vivia.oracle.glossary.lookup`, partagés avec la fiche de table et le tool `lookup_glossary` : un seul glossaire, un seul découpage.

### 5. Assemblage (code)

Faits + rédaction + expansion, puis `overrides/` par-dessus. Le LLM n'est rappelé que si le SQL ou le schéma change ; un ajout au glossaire rejoue seulement l'étape 4.

### Corrections manuelles

Les corrections se font dans des fichiers séparés, appliqués en dernier (étape 5) et jamais écrasés.

- Ne pas modifier `doc/` : il est régénéré à chaque exécution.
- Relire en priorité les colonnes en `confiance: basse` et les tables avec `pk_verifiee` = non.
- Corriger une table : écrire `artifacts/retrodoc/overrides/SCHEMA.TABLE.json`, avec uniquement les champs à corriger.

```json
{
  "grain": "une ligne = un tiers actif à la date de chargement",
  "colonnes": {
    "CD_SEG": { "description": "Segment commercial du tiers (PRO, PART, ENT).", "confiance": "haute" }
  }
}
```

- Corriger un terme dans toutes les tables : l'ajouter au glossaire central `src/vivia/oracle/glossary.json` (`{"TERME": {"terme", "type", "role"}}`), ce qui profite aussi aux fiches de table et au tool `lookup_glossary`. Commencer par ceux listés dans `termes_non_resolus`.

### Exemple de doc produite (table fictive)

```json
{
  "table": "SDETRG.F_ENCOURS",
  "description": "Encours des contrats de crédit, un instantané par chargement.",
  "grain": "une ligne = un contrat à la date de chargement",
  "pk": ["ID_CONTRAT", "DT_CHARGEMENT"],
  "pk_verifiee": true,
  "colonnes": {
    "MT_ENC_NET": {
      "description": "Encours net du contrat.",
      "regle_calcul": "MT_ENC_BRUT moins MT_PROV, 0 si négatif.",
      "preuve": [
        {"flux": "CH_RISQUE.F_P_ENCOURS", "operation": 2},
        {"flux": "CH_RISQUE.F_ENCOURS", "operation": 3}
      ],
      "confiance": "haute"
    },
    "CD_RGPT": {
      "description": "Code (CD_) de regroupement (RGPT, glossaire).",
      "preuve": [],
      "confiance": "basse"
    }
  },
  "termes_non_resolus": ["XQT"]
}
```

## 3. État

**La collecte des faits et une rédaction en une seule passe existent. La lecture par opération, la clé primaire et l'expansion par le glossaire restent à faire.**

### Existe

- Collecte des faits : colonnes, profil, flux, SQL des opérations.
- Rédaction de la table en une seule passe LLM (JSON validé par un schéma, 3 essais) : description, grain, puis description, règle de calcul et confiance de chaque colonne.
- Glossaire central : les segments du nom de la table et de ses colonnes qui y figurent sont donnés au prompt ; les autres sortent en `termes_non_resolus`, calculés par le code.
- Empreinte : pas de nouvel appel au LLM si les faits n'ont pas changé.
- Assemblage et corrections `overrides/`.

### Reste à faire

- **Faits** : 3 lignes d'exemple au lieu de 5, commentaires Oracle ignorés, description des opérations, candidats à la clé.
- **Étape 2** : une passe LLM par opération, et la preuve structurée (`flux`, `operation`) attachée par le code. Aujourd'hui, tout le SQL de la table part dans un seul prompt et aucune preuve n'est attachée.
- **Étape 3** : choix et contrôle de la clé primaire.
- **Étape 4** : expansion des noms dans le texte. Aujourd'hui, le code ne fait que lister les segments non résolus ; les définitions trouvées passent par le prompt.
- **`origine` des colonnes** : la reprendre du graphe de lineage comme fait ; elle n'est plus demandée au LLM.
- **Opérations trop longues** : mesurer la taille et écarter au-delà du seuil. Aujourd'hui, au-delà de 128k tokens, Ollama tronque le prompt sans erreur.

### Décisions

- **Opérations trop longues** : option A retenue pour démarrer. Les écarter et les documenter à la main dans `overrides/`, éventuellement avec un LLM en chat, groupe d'opérations par groupe. Option B, plus tard si A coûte trop de travail manuel : découper le SQL en blocs `WITH`, une passe LLM par CTE.
- **Seuil des opérations trop longues** : à fixer, sur la qualité des réponses du LLM (par exemple 150 000 caractères).
- **Passes LLM par opération** : une seule passe, ou une par sujet. Proposition : une seule, et une passe dédiée à la clé seulement si la qualité ne suit pas.

## 4. Limites

**Les règles de calcul viennent du LLM et ne sont pas vérifiées automatiquement.**

- **Règles de calcul** : paraphrasées par le LLM. La `confiance` est donnée par le LLM lui-même : elle sert à prioriser la relecture, pas à prouver la règle.
- **`origine` des colonnes** : plus produite du tout. Le graphe de lineage ([lineage.md](lineage.md)) la calcule de façon déterministe pour environ 90 % des colonnes, sans LLM : la faire deviner en plus n'apportait rien de vérifiable.
- **Profil sur échantillon** : taux de nulls et cardinalités approximatifs, d'où le contrôle de la clé sur toute la table.
- **Corrections obsolètes** : un fichier `overrides/` n'est pas invalidé quand le SQL change. Une correction peut devenir fausse sans alerte.
- **LLM local** (Ollama) : aucune donnée ne sort de la machine, mais la qualité dépend du modèle (noté dans `meta.modele`).
