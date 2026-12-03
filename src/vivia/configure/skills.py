"""Skills : un dossier = un skill Open WebUI, avec ses fichiers.

`SKILL.md` porte le frontmatter (`name`, `description`) et les regles de base ; les autres `.md`
du dossier (`references/*.md`) sont les fichiers du skill, au meme chemin relatif. Le modele
voit le skill dans <available_skills>, lit `SKILL.md` avec l'outil integre `view_skill`, puis
le fichier de reference utile avec `read_skill_file`.
"""

from pathlib import Path

from vivia.configure.client import OpenWebUI

PUBLIC_READ = [{"principal_type": "user", "principal_id": "*", "permission": "read"}]


def read_skill(folder: Path) -> dict:
    """Le skill du dossier : id et nom tires du frontmatter de `SKILL.md`, tous ses `.md`."""
    root = (folder / "SKILL.md").read_text(encoding="utf-8")
    head, sep, _ = root.removeprefix("---\n").partition("\n---\n")
    if not root.startswith("---\n") or not sep:
        raise ValueError(f"{folder}/SKILL.md: frontmatter --- name/description --- manquant")
    meta = dict(line.split(":", 1) for line in head.splitlines() if ":" in line)
    meta = {k.strip(): v.strip() for k, v in meta.items()}
    files = [
        {"path": p.relative_to(folder).as_posix(), "content": p.read_text(encoding="utf-8")}
        for p in sorted(folder.rglob("*.md"))
    ]
    return {
        "id": meta["name"],
        "name": meta["name"],
        "description": meta.get("description", ""),
        "files": files,
    }


def sync_skills(api: OpenWebUI, entries: list[dict]) -> None:
    for entry in entries:
        skill = read_skill(Path(entry["path"]))
        path = f"/api/v1/skills/id/{skill['id']}"
        current = api.get(path)
        if current is None:
            api.try_call("POST", "/api/v1/skills/create", skill)
        else:
            # L'API exige la version lue pour remplacer les fichiers ; inchanges, pas de version.
            version = {"expected_version_id": current.get("version_id")}
            api.try_call("POST", f"{path}/update", skill | version)
        # /update ignore les droits : ils ont leur endpoint, appele dans les deux cas.
        grants = PUBLIC_READ if entry.get("public", False) else []
        api.try_call("POST", f"{path}/access/update", {"access_grants": grants})
        print(f"  skill {skill['id']} ({len(skill['files'])} fichiers)")
