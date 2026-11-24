# Rétro-doc : documenter les tables à partir de ce qui existe

Cette page explique les concepts. Les commandes et options sont dans le
[README](../README.md#retro-doc).

## 1. Le problème

La plupart des tables du DWH n'ont pas de documentation, ou une documentation périmée. Or
l'agent vivia, comme un nouvel arrivant, écrit du SQL juste seulement s'il sait :
- ce que contient une table ;
- ce que représente une ligne ;
- comment chaque colonne est calculée.

Ces informations existent, mais éparpillées :
- dans le dictionnaire Oracle (types, commentaires, clés) ;
- dans les données (taux de nulls, valeurs) ;
- dans le framework ETL (flux, sources) ;
- surtout dans le SQL des opérations.

La rétro-doc les rassemble et en tire une documentation lisible.

## 2. Le principe : le code collecte, le LLM rédige

Un LLM laissé libre invente : un acronyme développé au hasard, une règle de calcul plausible
mais fausse. La rétro-doc sépare donc strictement deux rôles :

| | Qui | Exemples |
|---|---|---|
| **Faits** | le code, de façon déterministe | colonnes, types, clé primaire, taux de nulls, flux producteurs et consommateurs, SQL des opérations |
| **Rédaction** | le LLM, à partir des faits seulement | description de la table, grain, règle de calcul de chaque colonne en français |

Le LLM reçoit des règles strictes (`prompts/system.j2`) :
- **Aucune supposition** : une information absente s'écrit « non déterminé ».
- **Acronymes** : il n'en développe un que si le glossaire ou un commentaire Oracle le
  définit. Sinon il le liste dans `acronymes_non_resolus`.
- **Règles de calcul** : il paraphrase le SQL, sans rien ajouter. Une expression ambiguë finit
  par « (à confirmer) ».
- **Preuve** : chaque règle cite le flux et la CTE où elle se lit.
- **Confiance** : `haute` si lue directement dans le SQL, `moyenne` si déduite, `basse` si
  supposée.

Le LLM doit répondre en JSON conforme à un schéma (`doc.py`). Si la réponse est invalide,
l'erreur lui est renvoyée pour qu'il la corrige, avec 3 essais au plus.

## 3. Le cycle de vie d'une documentation

```mermaid
flowchart LR
  S["select<br/>tables les plus lues"] --> F["facts/<br/>faits du code"]
  F --> E{"empreinte<br/>changée ?"}
  E -- oui --> L["draft/<br/>texte du LLM"]
  E -- non --> K["draft/ existant<br/>réutilisé"]
  L --> D["doc/<br/>JSON final"]
  K --> D
  O["overrides/<br/>corrections humaines"] --> D
```

1. **Sélection** (`select`) : les N tables SDA/SDE lues par le plus de flux, d'après
   `V_M_TRAC_DATA`. On documente d'abord ce qui sert le plus.
2. **Faits** (`facts/`) : tout ce que le code sait de la table, sans LLM :
   - dictionnaire ;
   - profil sur échantillon et 5 lignes d'exemple ;
   - flux qui l'écrivent et qui la lisent, avec leur fréquence ;
   - SQL de toutes les opérations de ces flux, tables intermédiaires comprises ;
   - colonnes des tables sources ;
   - termes du glossaire présents dans la table ou son SQL.
3. **Empreinte** : un hash du SQL, du schéma, des sources et du glossaire, sans les
   statistiques. Si elle n'a pas changé, le texte précédent est réutilisé et le LLM n'est pas
   rappelé. Relancer souvent coûte donc presque rien.
4. **Rédaction** (`draft/`) : le texte du LLM, avec le modèle et la date.
5. **Assemblage** (`doc/`) : faits + rédaction, puis les **corrections humaines** par-dessus.

## 4. Corriger une documentation

Un expert qui relit et trouve une erreur ne modifie pas `doc/`, qui est régénéré à chaque run.
Il écrit `artifacts/retrodoc/overrides/SCHEMA.TABLE.json`, avec seulement les champs à
corriger :

```json
{
  "grain": "une ligne = un tiers actif à la date de chargement",
  "colonnes": {
    "CD_SEG": { "description": "Segment commercial du tiers (PRO, PART, ENT).", "confiance": "haute" }
  }
}
```

Ce fichier est fusionné par-dessus le résultat et gagne toujours. Une régénération ne l'écrase
jamais.

Le **glossaire** (`artifacts/retrodoc/glossaire.json`, `{"ACRONYME": "définition"}`) est le
levier le plus efficace. Chaque acronyme ajouté sera développé dans toutes les tables qui
l'emploient, et la liste `acronymes_non_resolus` dit lesquels ajouter en priorité.

## 5. Le document produit

Un JSON par table (`doc/SCHEMA.TABLE.json`) :

| Champ | Contenu | Source |
|---|---|---|
| `description`, `grain` | à quoi sert la table, ce que représente une ligne | LLM |
| `pk`, `flux_producteurs`, `flux_consommateurs`, `sources` | structure et place dans l'ETL | code |
| `colonnes.<NOM>` | type, commentaire, taux de nulls, cardinalité | code |
| | description, `regle_calcul`, `origine`, `preuve`, `confiance` | LLM |
| `acronymes_non_resolus` | acronymes à ajouter au glossaire | LLM |
| `meta` | empreinte, modèle, date, taille de l'échantillon | code |

**Lire `confiance`** : à `basse`, le LLM a supposé. Ces colonnes sont à relire en priorité,
ou à corriger par un fichier `overrides/`.

## 6. Limites

- **Les règles de calcul sont paraphrasées par le LLM.** Elles sont fidèles au SQL quand
  `confiance` vaut `haute`, mais ne sont pas vérifiées automatiquement.
- **L'`origine` des colonnes est déduite par le LLM** à partir du SQL. Le graphe de lineage
  ([lineage.md](lineage.md)) la calcule maintenant de façon déterministe pour environ 90 % des
  colonnes. Le brancher comme un fait est la prochaine amélioration.
- **Profil sur échantillon** : les taux de nulls et les cardinalités sont des estimations.
- **LLM local** (Ollama par défaut) : rien ne sort de la machine, mais la qualité dépend du
  modèle. Le modèle utilisé est noté dans `meta.modele`.

## 7. Où est le code

| Fichier | Rôle |
|---|---|
| `src/vivia/retrodoc/collect.py` | faits : dictionnaire, profil, exemples, flux, SQL, glossaire |
| `src/vivia/retrodoc/sql.py` | requêtes Oracle de la rétro-doc |
| `src/vivia/retrodoc/llm.py` | appel au LLM (sortie JSON validée, nouvel essai en cas d'erreur) |
| `src/vivia/retrodoc/prompts/` | consignes (`system.j2`) et présentation des faits (`table.j2`) |
| `src/vivia/retrodoc/doc.py` | schéma de la rédaction et assemblage du document final |
| `src/vivia/retrodoc/cli.py` | commandes `select` et `run`, empreinte, stockage |
