"""Bench de l'agent : mesurer l'effet d'un prompt systeme et d'un jeu d'outils.

Le modele est interroge directement sur son API OpenAI-compatible, sans Open WebUI : le prompt
systeme est le fichier du depot, les outils sont ceux de `vivia.tools`, et la boucle d'appels
d'outils tourne ici. Ce que mesure le bench est donc attribuable a ce qu'on change, pas a la
version d'Open WebUI.

Une chaine, une commande (`vivia-bench`) :

    benchmark_questions/  ->  harness.ask  ->  judge.score  ->  rapport
    le dataset                la reponse       les notes

Les questions (`01.md`) et leurs reponses de reference (`01.answer.md`) sont ecrites a la main
et commitees : une reference tiree de la reponse d'un modele ne mesurerait que la capacite a
la repeter, et un dataset qui bouge rend deux campagnes incomparables.
"""
