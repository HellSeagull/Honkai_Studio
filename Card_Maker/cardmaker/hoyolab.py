"""HoYoLAB Battle Chronicle: every character of your own account (was server.ps1 in the web app).

The login cookies are in secrets/hoyolab.dat, written by set-hoyolab-login.bat: PowerShell's
ConvertFrom-SecureString output, i.e. the hex of a Windows DPAPI blob of the UTF-16 text, readable only by your
Windows account. Each fetch is saved to saves/hoyolab/<uid>.json and reused when HoYoLAB is unreachable.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import random
import string
import time
import urllib.request
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from studio.i18n import _

from .data import APP_DIR

SECRET = APP_DIR / "secrets" / "hoyolab.dat"
HOYO_DIR = APP_DIR / "saves" / "hoyolab"
ENKA_DIR = APP_DIR / "saves" / "enka"
BUILD_DIR = APP_DIR / "saves" / "builds"
SERVERS = {"6": "prod_official_usa", "7": "prod_official_eur", "8": "prod_official_asia", "9": "prod_official_cht"}
ROLES_URL = "https://api-account-os.hoyolab.com/account/binding/api/getUserGameRolesByLtoken?game_biz=hkrpg_global"
AVATARS_URL = "https://bbs-api-os.hoyolab.com/game_record/hkrpg/api/avatar/info?server={server}&role_id={uid}&need_wiki=true"
SALT = "6s25p5ox5y14umn1p61aqyyvbvvl3lrt"     # the HoYoLAB website's "dynamic secret" salt


class HoyoError(Exception):
    pass


def has_login() -> bool:
    return SECRET.exists()


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _cookie() -> str:
    if not SECRET.exists():
        raise HoyoError(_("No HoYoLAB login saved yet: run set-hoyolab-login.bat in the Card_Maker folder."))
    raw = bytes.fromhex(SECRET.read_text(encoding="ascii").strip())
    buf = ctypes.create_string_buffer(raw, len(raw))
    src, out = _Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _Blob()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out)):
        raise HoyoError(_("Could not read the HoYoLAB login (saved by another Windows account?). Run set-hoyolab-login.bat again."))
    try:
        return ctypes.string_at(out.pbData, out.cbData).decode("utf-16-le")
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def _ds() -> str:
    t = int(time.time())
    r = "".join(random.choice(string.ascii_lowercase + string.digits) for _x in range(6))
    return f"{t},{r},{hashlib.md5(f'salt={SALT}&t={t}&r={r}'.encode()).hexdigest()}"


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={
        "Cookie": _cookie(), "DS": _ds(), "x-rpc-app_version": "1.5.0", "x-rpc-client_type": "5",
        "x-rpc-language": "en-us", "Origin": "https://act.hoyolab.com", "Referer": "https://act.hoyolab.com/",
        "User-Agent": "CardMakerHSR/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def roles() -> list[dict]:
    """Star Rail accounts linked to the login: [{game_uid, nickname, region…}]."""
    j = _get(ROLES_URL)
    if j.get("retcode") != 0:
        raise HoyoError(_("HoYoLAB: {message} (code {code})").format(message=j.get("message"), code=j.get("retcode")))
    return (j.get("data") or {}).get("list") or []


def avatars(uid: str) -> tuple[dict, str]:
    """(the avatar/info answer, note). Online when possible (and saved), else the saved copy."""
    server = SERVERS.get(str(uid)[:1])
    if not server:
        raise HoyoError(_("Unknown server for UID {uid}").format(uid=uid))
    file = HOYO_DIR / f"{uid}.json"
    try:
        body = _get(AVATARS_URL.format(server=server, uid=uid))
        if body.get("retcode") == 0:
            HOYO_DIR.mkdir(parents=True, exist_ok=True)
            file.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
            return body, _("fetched and saved on this PC")
        err = _("HoYoLAB: {message} (code {code})").format(message=body.get("message"), code=body.get("retcode"))
    except HoyoError:
        raise
    except Exception as e:                           # offline, timeout…
        err = str(e)
    if file.exists():
        return json.loads(file.read_text(encoding="utf-8")), _("saved copy (HoYoLAB unavailable: {error})").format(error=err)
    raise HoyoError(err)


def saved(folder: Path) -> list[tuple[str, str]]:
    """[(name, 'YYYY-MM-DD HH:MM')], newest first."""
    if not folder.is_dir():
        return []
    files = sorted(folder.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    return [(f.stem, datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M")) for f in files]
