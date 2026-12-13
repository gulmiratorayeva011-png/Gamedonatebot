"""ID bo'yicha nickname tekshirish. Soxta nickname HECH QACHON qaytarilmaydi.

Natija: {"status": "ok"|"invalid"|"unavailable", "nickname":..., "display":...}
"""
import os
import httpx

TIMEOUT = httpx.Timeout(8.0)


async def check_nickname(game: str, game_id: str) -> dict:
    game_id = game_id.strip()
    try:
        if game == "roblox":
            return await _roblox(game_id)
        return await _generic(game, game_id)
    except (httpx.HTTPError, ValueError):
        return {"status": "unavailable"}


async def _roblox(uid: str) -> dict:
    if not uid.isdigit():
        return {"status": "invalid"}
    async with httpx.AsyncClient(timeout=TIMEOUT) as c:
        r = await c.get(f"https://users.roblox.com/v1/users/{uid}")
    if r.status_code in (400, 404):
        return {"status": "invalid"}
    if r.status_code != 200:
        return {"status": "unavailable"}
    d = r.json()
    if not d.get("name"):
        return {"status": "invalid"}
    return {"status": "ok", "nickname": d["name"], "display": d.get("displayName") or d["name"]}


async def _generic(game: str, gid: str) -> dict:
    key = game.upper()
    url = os.getenv(f"NICK_API_{key}_URL", "").strip()
    if not url or "{id}" not in url:
        return {"status": "unavailable"}
    headers = {}
    token = os.getenv(f"NICK_API_{key}_KEY", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    field = os.getenv(f"NICK_API_{key}_FIELD", "nickname")
    async with httpx.AsyncClient(timeout=TIMEOUT) as c:
        r = await c.get(url.replace("{id}", gid), headers=headers)
    if 400 <= r.status_code < 500:
        return {"status": "invalid"}
    if r.status_code != 200:
        return {"status": "unavailable"}
    nick = r.json().get(field)
    if not nick:
        return {"status": "invalid"}
    return {"status": "ok", "nickname": str(nick), "display": str(nick)}
