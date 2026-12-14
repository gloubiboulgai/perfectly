# vivia

Tout se lance depuis la racine du depot. Avant de pousser : `make lint`, `make test`,
`uv run pyright` (0 erreur).

## Code

- Le plus simple possible : pour chaque fonction, classe, argument ou option, se demander s'il
  est utile, s'il peut etre plus simple, s'il peut avoir moins d'options, et s'il existe une
  facon plus simple de resoudre le probleme.
- Toutes les fonctions sont typees, `-> None` compris (regle ruff `ANN`).
- Configuration : `from vivia.settings import settings`, jamais `os.getenv`/`os.environ`. Les
  champs portent le nom de leur variable d'environnement, en majuscules (`settings.ORACLE_DSN`).
- Chemins relatifs a la racine (`Path("vivia.toml")`), jamais calcules depuis `__file__`.
- Fichiers texte : `encoding="utf-8"` explicite (`read_text`, `write_text`, `open`). Sans lui,
  Windows lit et ecrit en cp1252 : un accent ou un `→` casse la lecture ou l'ecriture.

## Ajouter un outil MCP

Un outil = un fichier `src/vivia/tools/<categorie>/<verbe_objet>.py`, dont la fonction du meme
nom est decoree par `@tool`. Pour l'activer, l'importer et l'ajouter a `TOOLS` dans
`src/vivia/mcp.py` : un outil absent de cette liste n'est pas servi. Modele a copier :
`tools/explore/list_distinct_values.py`.

Le fichier a trois sections, dans cet ordre (une section vide est omise) :

1. `# --- queries ---` : le SQL en constantes. Binds `:nom` pour les valeurs ; `{...}` seulement
   pour des identifiants deja valides (`resolve`, `ensure_identifier`).
2. `# --- format ---` : les fonctions `_report(...)` qui produisent le texte renvoye.
3. `# --- tool ---` : la fonction `@tool` : normaliser l'entree, construire le SQL,
   `client.fetch`, formater.

Ce qui sert a plusieurs outils vit hors de `vivia/tools/` : `vivia/oracle/` (`format.py`,
`framework.py`, `identifiers.py`...), `vivia/lineage/` (`graph.py`) ou `vivia/documentation.py`. Tout module de `tools/`
est un outil.

Regles, verifiees par `tests/test_tools_architecture.py` :

- Interface en anglais : nom `verbe_objet` en snake_case, arguments en snake_case, docstring et
  descriptions. Les messages renvoyes au modele restent en francais.
- Docstring de 100 a 500 caracteres. Premiere ligne : une phrase de 100 caracteres au plus, qui
  commence par une majuscule et finit par un point. Une ligne `Example: outil(...)`, appel
  valide de l'outil avec ses vrais arguments.
- Chaque argument : `Annotated[type, Field(description=...)]`, description de 20 a 200
  caracteres ; pour un texte libre, une valeur d'exemple `(e.g. ...)`.
- Retour `str`. Un resultat que l'utilisateur doit voir en entier renvoie un `Display`
  (`vivia.display`, sous-classe de `str`), construit par `display.table(texte, titre, colonnes,
  lignes)` ou `display.lineage(texte, titre, noeuds, liens, amont, detail)` (tables, ou colonnes
  avec leur `table` ; `detail` : un `display.table` montre a cote) : le modele recoit le texte,
  l'utilisateur voit le tableau ou le graphe complet dans l'app MCP `ui://vivia/display`
  (`display.html`), sans qu'il passe par le contexte, sous le `titre` qui dit ce qui est montre
  (le SQL de `run_select`, le depart, le sens et l'origine d'un lignage). Le texte ne dit pas que l'utilisateur
  voit le resultat : un sous-agent recoit le meme, et ses tableaux ne sont montres a personne.
  Pour une erreur, lever `LookupError` ou `ValueError` avec un message qui dit quoi faire ;
  `@tool` le renvoie en texte, jamais en exception.
- Lecture seule : SQL libre valide par `ensure_single_select`, fragment `WHERE` par
  `ensure_safe_fragment`.
