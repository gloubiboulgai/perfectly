"""Comptes et groupes."""

from vivia.configure.client import OpenWebUI


def sync_users(api: OpenWebUI, users: list[dict], groups: list[dict]) -> None:
    # /users/ s'arrete a 30 comptes par page : un membre au-dela serait retire de ses groupes.
    known = {u["email"]: u for u in api.call("GET", "/api/v1/users/all")["users"]}
    for user in users:
        if user["email"] not in known:
            payload = {k: v for k, v in user.items() if k != "groups"}
            created = api.try_call("POST", "/api/v1/auths/add", payload | {"profile_image_url": ""})
            if created:
                known[user["email"]] = created
        print(f"  user {user['email']}")

    by_name = {g["name"]: g for g in api.call("GET", "/api/v1/groups/")}
    for group in groups:
        existing = by_name.get(group["name"]) or api.call(
            "POST",
            "/api/v1/groups/create",
            {"name": group["name"], "description": group.get("description", "")},
        )
        members = [
            known[u["email"]]["id"]
            for u in users
            if group["name"] in u.get("groups", []) and u["email"] in known
        ]
        path = f"/api/v1/groups/id/{existing['id']}"
        api.try_call(
            "POST",
            f"{path}/update",
            {
                "name": group["name"],
                "description": group.get("description", ""),
                "permissions": group.get("permissions"),
            },
        )
        # /update ignore les membres : on ajoute les declares et retire les autres.
        current = {u["id"] for u in api.call("POST", f"{path}/users")}
        if missing := sorted(set(members) - current):
            api.try_call("POST", f"{path}/users/add", {"user_ids": missing})
        if extra := sorted(current - set(members)):
            api.try_call("POST", f"{path}/users/remove", {"user_ids": extra})
        print(f"  group {group['name']} ({len(members)} membre(s))")
