# À relire : que faire de la documentation métier générée depuis le SQL

Brainstorm du 2026-12-09. Rien n'est décidé ni implémenté ici.

## L'idée centrale

La rétro-doc ne contient rien que le SQL ne contienne déjà : elle le **compresse** et le
**traduit**. Le SQL dit *quoi*, jamais *pourquoi*. Sa valeur n'est donc pas d'être vraie, mais
d'**aider à trouver et à s'orienter** plus vite, pour un humain comme pour le LLM.

## Deux familles de documentation

| | **Concrète** (table, colonne : description, grain, cardinalité, valeurs) | **Métier** (opération, flux, chaîne) |
|---|---|---|
| Sert à | écrire une requête juste, joindre au bon grain | savoir où chercher, comprendre ce qui casse |
| Peut être fausse ? | se vérifie contre la base (`check_grain`, `list_distinct_values`) | invérifiable, c'est une paraphrase |
| Vieillit | à chaque changement de schéma | lentement : un flux change rarement de rôle |
| Erreur la plus chère | le grain : une mauvaise jointure donne des chiffres faux en silence | aucune grave : au pire, on cherche au mauvais endroit |

## Pour qui

| Qui | Concrète | Opération | Flux / chaîne |
|---|---|---|---|
| Dev ELT qui connaît le DWH | moyen | faible, il lit le SQL | faible |
| Dev nouveau, ou sur une chaîne qu'il ne connaît pas | fort | fort | **fort** : c'est sa carte |
| Analyste, utilisateur Tableau | **fort** (grain, sens des colonnes) | nul | faible |
| Astreinte, incident (« la chaîne X a planté ») | faible | moyen | **fort** : ce que ça bloque en aval, en mots métier |
| Métier, PO, gouvernance | faible | faible | **fort** : impact d'un changement, inventaire |
| LLM | **fort** pour écrire du SQL | moyen | **fort** pour choisir où chercher |

Le niveau métier sert surtout à ceux qui ne connaissent pas le code : nouveaux, astreinte,
métier, et le LLM, qui ne connaît rien au départ.

## Pour le LLM (via les tools)

### Où ça aide

- **Pour entrer dans le DWH** : la question arrive en mots métier (« où on calcule le score
  risque ? »). `find_tables` et `find_operations` cherchent déjà dans cette prose, c'est leur
  usage principal. Ajouter les descriptions de flux et de chaîne à l'index rendrait les
  questions larges trouvables.
- **Pour situer un objet en une ligne** : un outil qui renvoie un objet ajoute **une ligne
  par niveau au-dessus** (« flux `D_TIERS` : charge la dimension tiers · chaîne `DMD_LOAD` :
  datamart client »). Ça coûte une trentaine de tokens, et le modèle sait où il est sans appel
  de plus. Meilleur rapport coût/gain : `get_operation`, `list_operations`, `describe_table`
  (« alimentée par… »).
- **Dans le résumé par chaîne de `find_impacts` et `trace_column`** : quand le lignage est trop
  gros, le modèle doit choisir un zoom à l'aveugle parmi des noms de chaînes. Une ligne de
  description par chaîne rend ce choix pertinent, et la réponse devient « ça touche le
  reporting risque et la facturation » au lieu de « ça touche `DMD_LOAD` et `FAC_02` ».
- **Le grain dans `describe_table`** : il ne lit pas la rétro-doc aujourd'hui. Une ligne « une
  ligne = un tiers par jour » évite la majorité des mauvaises jointures. C'est la ligne de doc
  la plus rentable du projet.

### Où ça nuit

- **L'injecter partout** : le contexte grossit et le modèle répète la doc au lieu d'observer.
- **La présenter comme un fait** : le prompt dit « les commentaires mentent ». Une doc générée
  est un commentaire de plus. Il faut la marquer comme un *résumé du code, daté*, avec sa
  confiance, et que le modèle vérifie ce qui compte.
- **Pendant l'écriture du SQL** : seuls les vrais noms de colonnes comptent. La prose métier
  n'aide pas, et un nom paraphrasé peut même être recopié à tort.

## Pour l'app d'affichage (hors du contexte du LLM)

C'est l'endroit où le niveau métier ne coûte rien : les données d'un `Display` vont à l'app,
jamais au modèle.

- **Graphe de colonnes** : au survol d'une colonne, sa description, sa `regle_calcul` (qui
  paraphrase le SQL producteur, donc le « comment » de la flèche entrante) et sa `confiance`
  (« à vérifier » si basse). Mise en œuvre : `graph.report` ajoute `description` aux nœuds,
  lue dans un JSON sous `artifacts/` monté en lecture seule dans `mcp-ha` et `mcp-ai` ;
  `tooltip(b)` l'affiche dans `display.html`.
- **Au survol d'un lien** : le titre et une ligne de l'opération, tirés de
  `artifacts/documentation`. Une flèche épaisse regroupe plusieurs liens, donc plusieurs
  opérations : en afficher deux ou trois, puis « … et n autres ». Seulement si `regle_calcul`
  ne suffit pas.
- **Graphe de tables** (`get_dependencies`) : la description et le grain au survol, et, si les
  nœuds sont regroupés par chaîne, la description de la chaîne sur le groupe.
- **Pas** de description de flux ou de chaîne au survol d'une colonne : mauvais niveau. La
  colonne dit *ce que c'est*, le lien dit *comment*.

À vérifier avant : la clé du JSON de descriptions (`SCHEMA.TABLE.COLONNE` ou table puis
colonnes), la base qui l'a produit (HA ou AI) et sa date. Une description plus ancienne que le
graphe peut décrire une colonne qui a changé : afficher la date.

## Hors de Vivia : le plus gros levier, peut-être

- **La remettre dans Oracle** : `COMMENT ON TABLE/COLUMN`, ou les annotations 26ai (le skill
  `oracle-elt` a déjà un standard de documentation). SQL Developer, Tableau, le dictionnaire et
  `describe_table` la voient sans code en plus : la doc vit avec l'objet au lieu d'un JSON à
  côté. Relecture humaine avant (`override` existe pour ça) : écrire en base donne une
  autorité.
- **Un catalogue navigable** : une page par chaîne, puis flux, puis table, liée au graphe.
  L'outil d'accueil des nouveaux et de l'astreinte.
- **Détecter l'écart entre la doc et le code** : quand le SQL d'une opération change, sa doc
  est périmée. Un hash du SQL dans le JSON suffit à la signaler. Indispensable dès que la doc
  sort de Vivia.

## Ce qui ne vaut pas le coup

- Un outil `describe_chain` de plus : l'enrichissement par une ligne par niveau et
  `find_operations` couvrent le besoin.
- Des descriptions dans le texte renvoyé au modèle par `find_impacts` et `trace_column`, hors
  du résumé par chaîne : son contexte grossit, et il a déjà `describe_table` et
  `describe_operation`.
- Régénérer souvent la doc métier : elle bouge peu. La doc concrète doit suivre les changements
  de schéma.

## Ordre proposé

1. **Grain et description de table dans `describe_table`** : gain direct sur la justesse.
2. **Une ligne par niveau au-dessus** dans `get_operation`, `list_operations` et le résumé par
   chaîne de `find_impacts` et `trace_column`.
3. **Survols dans l'app** : colonnes, puis tables, puis liens.
4. **Mesurer avec le bench** : les mêmes questions avec et sans doc. Si les questions d'impact
   et d'orientation ne progressent pas, on arrête d'enrichir le contexte et la doc reste un
   produit pour les humains.
5. Plus tard : remonter la doc dans Oracle et la contrôler contre le code.

## La question ouverte

**Qui corrige ?** Une doc générée vaut le niveau de relecture qu'elle reçoit. Si personne ne
relit le niveau métier, il ne doit servir qu'à la recherche et à l'orientation, jamais
apparaître dans une réponse comme une affirmation.
