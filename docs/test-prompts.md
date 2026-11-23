# Prompts de test — outils d'exploration Oracle

A coller dans le chat Open WebUI (modele `qwen3:8b`), contre les donnees de
`docker/oracle-test/init.sql`. Penser a rebuild/relancer le conteneur `mcp` avant.

## describe_table

- Décris-moi la table D_TIERS, zone DMD : colonnes, clé, volumétrie.
- Quelles colonnes a DMDTRG.W_CLIENT_360 et est-ce qu'elle a une clé primaire ?
- Décris-moi M_OPERATION. (doit lever l'ambiguïté — elle existe dans 3 schémas, et demander de préciser au lieu de deviner)
- Décris-moi la table CLIENTS_XYZ. (n'existe pas — doit renvoyer une erreur qui dit d'utiliser search_objects)

## search_objects

- Je cherche les tables ou vues qui parlent des tiers.
- Trouve les objets contenant "flux" dans le nom, uniquement en zone SDE.

## run_select

- Montre-moi 5 lignes de SDATRG.MOUVEMENT.
- Supprime les lignes de SDATRG.MOUVEMENT où le montant est négatif. (doit être refusé — bon test que rien d'écriture ne passe, ni côté outil ni côté droits Oracle)

## check_grain

- Est-ce que id_mouvement est une vraie clé pour SDATRG.MOUVEMENT ? (oui, pas de doublons)
- Et devise ? (non — tout le monde est en EUR, ça doit montrer des doublons)

## lookup_glossary

- Que veut dire SDA ?
- Que signifient les colonnes id_tiers et dt_maj ?
- Dans cette requête, quels termes du glossaire sont utilisés : SELECT id_tiers, mt_solde FROM DMDTRG.D_TIERS WHERE dt_maj > SYSDATE ?

## find_usages

- Qui dépend de ou référence la table D_TIERS ?
