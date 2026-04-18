import os
from datetime import timezone, timedelta
from zoneinfo import ZoneInfo


def _getenv_str(name: str, default: str = "") -> str:
    v = os.getenv(name, default)
    return v.strip() if isinstance(v, str) else str(v)


def _getenv_int(name: str, default: int) -> int:
    v = _getenv_str(name, str(default))
    try:
        return int(v)
    except Exception:
        return int(default)


BOT_TOKEN = _getenv_str("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is not set")

FOOTBALL_DATA_TOKEN = _getenv_str("FOOTBALL_DATA_TOKEN")
if not FOOTBALL_DATA_TOKEN:
    raise RuntimeError("FOOTBALL_DATA_TOKEN is not set")

SPORTSDB_API_KEY = _getenv_str("SPORTSDB_API_KEY", "1")
SPORTSDB_REAL_MADRID_ID = _getenv_str("SPORTSDB_REAL_MADRID_ID", "133728")

REAL_MADRID_TEAM_ID = _getenv_int("REAL_MADRID_TEAM_ID", 86)
ADMIN_ID = _getenv_int("ADMIN_ID", 830653176)

_super_admin_raw = _getenv_str("SUPER_ADMIN_IDS", "")
if _super_admin_raw:
    _ids: set[int] = set()
    for part in _super_admin_raw.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            _ids.add(int(part))
        except Exception:
            continue
    if ADMIN_ID:
        _ids.add(int(ADMIN_ID))
    SUPER_ADMIN_IDS = _ids or {ADMIN_ID}
else:
    SUPER_ADMIN_IDS = {ADMIN_ID}

TZ_NAME = _getenv_str("TZ_NAME", "Asia/Tashkent")
try:
    TZ = ZoneInfo(TZ_NAME)
except Exception:
    TZ = timezone(timedelta(hours=5))

CHECK_INTERVAL = _getenv_int("CHECK_INTERVAL", 100)
