"""Client REST d'Open WebUI, authentifie en admin."""

import tomllib
from pathlib import Path
from typing import Any

import httpx

# Reponse JSON d'Open WebUI : sa forme depend de l'endpoint, les appelants la lisent comme
# un dict ou une liste selon l'appel.
type Json = Any

PUBLIC_READ = [{"principal_type": "user", "principal_id": "*", "permission": "read"}]


def load_config() -> dict:
    """`vivia.toml` + `vivia.users.toml` (comptes et mots de passe, non commite)."""
    users = Path("vivia.users.toml")
    if not users.exists():
        raise SystemExit(f"{users} absent (copier vivia.users.toml.example)")
    return tomllib.loads(Path("vivia.toml").read_text(encoding="utf-8")) | tomllib.loads(
        users.read_text(encoding="utf-8")
    )


def deep_merge(base: object, patch: dict) -> dict:
    """Etat courant + patch declare, en descendant dans les sous-objets."""
    merged = dict(base) if isinstance(base, dict) else {}
    for key, value in patch.items():
        current = merged.get(key)
        merged[key] = deep_merge(current, value) if isinstance(value, dict) else value
    return merged


class OpenWebUI:
    def __init__(self, url: str, admin: dict[str, str]) -> None:
        self.http = httpx.Client(base_url=url.rstrip("/"), timeout=30)
        # Cree l'admin si la base est vide ; sinon refuse (400/403), et c'est normal.
        signup = self.http.post("/api/v1/auths/signup", json=admin)
        creds = {"email": admin["email"], "password": admin["password"]}
        res = self.http.post("/api/v1/auths/signin", json=creds)
        if not res.is_success:
            raise SystemExit(
                f"signin {admin['email']} -> {res.status_code} {res.text[:200]}\n"
                f"signup -> {signup.status_code} {signup.text[:200]}\n"
                "Un autre compte est peut-etre deja admin, ou le mot de passe de "
                "vivia.users.toml differe de celui en base."
            )
        token = res.json()["token"]
        self.http.headers["Authorization"] = f"Bearer {token}"

    def call(self, method: str, path: str, body: Json = None) -> Json:
        res = self.http.request(method, path, json=body)
        res.raise_for_status()
        return res.json()

    def get(self, path: str) -> Json:
        """Lecture silencieuse : None si la ressource n'existe pas."""
        res = self.http.get(path)
        return res.json() if res.is_success else None

    def try_call(self, method: str, path: str, body: Json = None) -> Json:
        try:
            return self.call(method, path, body)
        except httpx.HTTPStatusError as err:
            print(f"  ! {method} {path} -> {err.response.status_code} {error_detail(err.response)}")
            return None


def error_detail(res: httpx.Response) -> str:
    """Le message d'erreur, sans le corps envoye : un 422 de FastAPI le recopie (`input`), cles
    de connexion comprises."""
    try:
        detail = res.json()["detail"]
    except (ValueError, KeyError, TypeError):
        return res.text[:160]
    if isinstance(detail, list):  # 422 : un message par champ refuse
        detail = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in detail)
    return str(detail)[:160]


def access_grants(api: OpenWebUI, entry: dict) -> list[dict]:
    """Droits de `entry` : tous lisent (`public = true`), ses `groups` lisent, ses `editors` lisent
    et modifient (noms de groupes) ; sans rien, l'admin seul.

    Open WebUI ne deduit pas la lecture de l'ecriture : un editeur recoit les deux.
    """
    grants = PUBLIC_READ if entry.get("public") else []
    editors = entry.get("editors", [])
    named = [(n, "read") for n in entry.get("groups", []) + editors]
    named = list(dict.fromkeys(named + [(n, "write") for n in editors]))
    if not named:
        return grants
    ids = {g["name"]: g["id"] for g in api.call("GET", "/api/v1/groups/")}
    if unknown := sorted({n for n, _ in named} - set(ids)):
        raise SystemExit(f"groupe(s) {unknown} absent(s) d'Open WebUI ; groupes : {sorted(ids)}")
    return grants + [
        {"principal_type": "group", "principal_id": ids[name], "permission": permission}
        for name, permission in named
    ]
