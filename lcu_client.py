import base64
import os
import re
import subprocess
import urllib3
import requests
from config import COMMON_LOCKFILE_PATHS
from champion_data import get_champion_name, infer_role_from_champ

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def _find_lockfile_credentials() -> tuple[str, str] | None:
    """Busca el archivo lockfile oficial del cliente de LoL (100% solo lectura)."""
    for path in COMMON_LOCKFILE_PATHS:
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    parts = f.read().strip().split(":")
                if len(parts) >= 4:
                    return parts[2], parts[3]  # port, password
            except Exception:
                continue

    # Respaldo: detectar ruta del cliente por proceso LeagueClientUx.exe si está en otro disco
    try:
        cmd = [
            "powershell",
            "-NoProfile",
            "-Command",
            "(Get-CimInstance Win32_Process -Filter \"name='LeagueClientUx.exe'\").CommandLine",
        ]
        out = subprocess.check_output(cmd, text=True, timeout=3, stderr=subprocess.DEVNULL)
        port_m = re.search(r"--app-port=(\d+)", out)
        tok_m = re.search(r"--remoting-auth-token=([\w-]+)", out)
        if port_m and tok_m:
            return port_m.group(1), tok_m.group(1)
    except Exception:
        pass

    return None


def _map_lcu_position(pos: str, champ_fallback: str = "") -> str:
    p = (pos or "").strip().lower()
    mapping = {
        "top": "Top",
        "jungle": "Jungla",
        "middle": "Mid",
        "bottom": "ADC",
        "utility": "Support",
    }
    if p in mapping:
        return mapping[p]
    if champ_fallback and champ_fallback != "Sin elegir":
        return infer_role_from_champ(champ_fallback, "")
    return "ADC"


def _find_direct_opponent(my_role_label: str, enemy_entries: list[dict]) -> str | None:
    """Identifica al probable rival directo de mi línea entre los picks enemigos revelados."""
    if not enemy_entries:
        return None
    # 1) Coincidencia exacta si LCU informa assignedPosition del enemigo
    for e in enemy_entries:
        if e.get("role") == my_role_label and e.get("champ") != "Sin elegir":
            return e["champ"]
    # 2) Inferencia por campeón enemigo
    for e in enemy_entries:
        c = e.get("champ", "")
        if c and c != "Sin elegir" and infer_role_from_champ(c, "") == my_role_label:
            return c
    return None


def poll_champ_select() -> dict | None:
    """
    Consulta en SOLO LECTURA /lol-champ-select/v1/session.
    Retorna None si el cliente no está abierto o no está en selección de campeones.
    """
    creds = _find_lockfile_credentials()
    if not creds:
        return None

    port, password = creds
    token = base64.b64encode(f"riot:{password}".encode("utf-8")).decode("utf-8")
    headers = {"Authorization": f"Basic {token}"}
    url = f"https://127.0.0.1:{port}/lol-champ-select/v1/session"

    try:
        resp = requests.get(url, headers=headers, verify=False, timeout=1.5)
        if resp.status_code != 200:
            return None
        session = resp.json()
    except Exception:
        return None

    local_cell = session.get("localPlayerCellId")
    my_team = session.get("myTeam", [])
    their_team = session.get("theirTeam", [])
    actions = session.get("actions", [])

    # Mapa auxiliar de picks/bans en progreso y detección de fase de BAN
    action_picks: dict[int, int] = {}
    my_champ_locked = False
    is_ban_phase = False
    my_ban_completed = False
    banned_ids: set[int] = set()

    bans_obj = session.get("bans", {}) or {}
    for cid in (bans_obj.get("myTeamBans", []) or []) + (bans_obj.get("theirTeamBans", []) or []):
        if cid and int(cid) > 0:
            banned_ids.add(int(cid))

    for group in actions:
        for act in group:
            atype = act.get("type")
            cid = int(act.get("championId", 0) or 0)
            if atype == "pick" and cid > 0:
                action_picks[act.get("actorCellId")] = cid
                if act.get("actorCellId") == local_cell and act.get("completed") is True:
                    my_champ_locked = True
            elif atype == "ban":
                if act.get("completed") is True and cid > 0:
                    banned_ids.add(cid)
                    if act.get("actorCellId") == local_cell:
                        my_ban_completed = True
                elif act.get("isInProgress") is True:
                    is_ban_phase = True

    my_champ = "Sin elegir"
    my_role = ""
    allies = []
    ally_hovers = []
    for p in my_team:
        cid = p.get("championId") or p.get("championPickIntent") or action_picks.get(p.get("cellId"), 0)
        cname = get_champion_name(cid)
        if p.get("cellId") == local_cell:
            my_champ = cname
            my_role = p.get("assignedPosition", "")
        elif cname != "Sin elegir":
            allies.append(cname)
            ally_hovers.append(cname)

    enemies = []
    enemy_entries = []
    for p in their_team:
        cid = p.get("championId") or action_picks.get(p.get("cellId"), 0)
        cname = get_champion_name(cid)
        if cname != "Sin elegir":
            enemies.append(cname)
            enemy_entries.append(
                {
                    "champ": cname,
                    "role": _map_lcu_position(p.get("assignedPosition", ""), cname),
                }
            )

    my_role_label = _map_lcu_position(my_role, my_champ)
    direct_opponent = _find_direct_opponent(my_role_label, enemy_entries)

    banned_champs = [
        get_champion_name(cid) for cid in banned_ids if get_champion_name(cid) != "Sin elegir"
    ]

    return {
        "in_champ_select": True,
        "is_ban_phase": is_ban_phase,
        "my_ban_completed": my_ban_completed,
        "my_champ": my_champ,
        "my_champ_locked": my_champ_locked,
        "my_role": my_role,
        "my_role_label": my_role_label,
        "direct_opponent": direct_opponent,
        "allies": allies,
        "ally_hovers": ally_hovers,
        "enemies": enemies,
        "banned_champs": banned_champs,
    }
