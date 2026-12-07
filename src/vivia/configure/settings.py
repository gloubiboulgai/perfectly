"""Sections de configuration `[api."<chemin>"]`."""

from pathlib import Path

from vivia.configure.client import OpenWebUI, deep_merge


def read_files(patch: dict) -> dict:
    """`CLE_FILE = "chemin"` devient `CLE`, avec le contenu du fichier : un prompt se relit et se
    diffe mieux dans un Markdown que dans le TOML."""
    return {
        key.removesuffix("_FILE"): (
            Path(value).read_text(encoding="utf-8").strip() if key.endswith("_FILE") else value
        )
        for key, value in patch.items()
    }


def sync_api(api: OpenWebUI, sections: dict[str, dict]) -> None:
    """Patch declaratif : l'etat courant est relu, fusionne, puis repousse entier.

    Ces endpoints exigent le formulaire complet (un champ absent => 422), d'ou
    la relecture ; le chemin de lecture est le chemin d'ecriture sans `/update`. Une lecture
    ratee arrete tout : repousser le seul patch effacerait le reste de la section.
    """
    for path, patch in sections.items():
        current = api.call("GET", f"/api/v1/{path.removesuffix('/update')}")
        api.try_call("POST", f"/api/v1/{path}", deep_merge(current, read_files(patch)))
        print(f"  {path}")
