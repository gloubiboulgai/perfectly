"""Bench de l'agent : mesurer l'effet d'un prompt systeme et d'un jeu d'outils.

Le modele est interroge directement sur son API OpenAI-compatible, sans Open WebUI : le prompt
systeme est un fichier, les outils sont ceux d'un serveur MCP importe (celui du depot par
defaut), et la boucle d'appels d'outils tourne ici. Ce que mesure le bench est donc attribuable
a ce qu'on change, pas a la version d'Open WebUI.

Une chaine, une commande (`vivia-bench <campagne.toml>`), un run par candidat :

    benchmark_questions/  ->  harness.ask  ->  judge.score  ->  rapport  ->  compare
    le dataset                la reponse       les notes                    les runs entre eux

Les questions et leurs references (`<type>/[<categorie>/]<slug>.md`) sont ecrites a la main et
commitees : une reference tiree de la reponse d'un modele ne mesurerait que la capacite a
la repeter, et un dataset qui bouge rend deux campagnes incomparables.
"""
