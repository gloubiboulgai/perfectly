"""Sections de configuration `[api."<chemin>"]`."""

from vivia.configure.client import OpenWebUI, deep_merge


def sync_api(api: OpenWebUI, sections: dict[str, dict]) -> None:
    """Patch declaratif : l'etat courant est relu, fusionne, puis repousse entier.

    Ces endpoints exigent le formulaire complet (un champ absent => 422), d'ou
    la relecture ; le chemin de lecture est le chemin d'ecriture sans `/update`. Une lecture
    ratee arrete tout : repousser le seul patch effacerait le reste de la section.
    """
    for path, patch in sections.items():
        current = api.call("GET", f"/api/v1/{path.removesuffix('/update')}")
        stored = api.try_call("POST", f"/api/v1/{path}", deep_merge(current, patch))
        print(f"  {path}")
        # Un serveur d'outils sans access_grants est reserve a l'admin : les autres comptes
        # recoivent les modeles qui l'attachent, mais sans leurs outils, et sans erreur.
        for conn in (stored or {}).get("TOOL_SERVER_CONNECTIONS", []):
            if not (conn.get("config") or {}).get("access_grants"):
                name = (conn.get("info") or {}).get("id") or conn["url"]
                print(f"  ! serveur d'outils {name} reserve a l'admin : sans config.access_grants")
