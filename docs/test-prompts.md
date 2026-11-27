# Prompts de test — outils d'exploration Oracle

A coller dans le chat Open WebUI (modele `qwen3:8b`), contre les donnees de
`docker/oracle-test/init.sql`. Penser a rebuild/relancer le conteneur `mcp` avant.

## describe_table

- Décris-moi la table D_TIERS, zone DMD : colonnes, clé, volumétrie.
- Quelles colonnes a DMDTRG.W_CLIENT_360 et est-ce qu'elle a une clé primaire ?
- Décris-moi M_OPERATION. (doit lever l'ambiguïté — elle existe dans 3 schémas, et demander de préciser au lieu de deviner)
- Décris-moi la table CLIENTS_XYZ. (n'existe pas — doit renvoyer une erreur qui dit d'utiliser search_objects)
- Décris-moi SDEINT.P_TIERS. (mauvais schéma — l'erreur doit citer SDETRG.P_TIERS et SDEINT.V_P_TIERS)

## search_objects

- Je cherche les tables ou vues qui parlent des tiers.
- Trouve les objets contenant "flux" dans le nom, uniquement en zone SDE.
- Cherche V_P_TIERS$C. (doit trouver la table SDETRG.P_TIERS et sa vue SDEINT.V_P_TIERS sur une ligne)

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

## list_distinct_values

- Quelles sont les valeurs possibles de type_mouvement dans SDATRG.MOUVEMENT ?
- Liste les devises utilisées dans les mouvements. (une seule : EUR)

## get_dependencies

- D'où vient la table P_FLUX ? (source : MOUVEMENT, zone SDA)
- Et STG_FLUX ? Remonte jusqu'aux sources applicatives. (doit rappeler l'outil sur P_FLUX)

## get_operation

- Montre-moi le SQL qui alimente P_TIERS.
- Donne-moi l'opération 2 du flux P_FLUX, chaîne SDE_LOAD.

## search_operations

- Quelles opérations utilisent #PNDATE# ?
- Où est lue la vue SDAINT.V_MOUVEMENT ?

## list_operations

- Liste les opérations de la chaîne SDE_LOAD.
- Combien de lignes fait le SQL du flux P_TIERS ?

## get_lineage

- Fais-moi le lineage par colonne de ce SQL : INSERT INTO SDETRG.P_TIERS (ID_TIERS, NOM) SELECT t.ID_TIERS, t.NOM FROM SDAINT.V_TIERS t
- Quel est le lineage par table de l'opération 1 du flux P_TIERS ? (doit enchaîner get_operation puis get_lineage avec `target`)

## trace_column

- D'où vient la colonne NOM de SDETRG.P_TIERS ?
- Comment est calculé MT_PMNT dans F_AF_PMNT_DTL ? (doit enchaîner trace_column puis get_operation sur le saut voulu)
- D'où vient CD_TIERS ? (nom sans table : doit demander laquelle ou chercher avec search_objects)

## find_impacts

- Si on supprime la colonne CD_SEG de SDEINT.V_P_TIERS, qu'est-ce qui est impacté ?
- Quelles tables du DMD dépendent de SDESTG.T_CLIENT.CD_TIERS ?
