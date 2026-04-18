
# ⚠️ Keep your tokens secret! Do not share them publicly.
BOT_TOKEN = "8479611730:AAHaEeH10iIB_cE4TG5aIkU8j06skN_if3g"
FOOTBALL_DATA_TOKEN = "d5350b7ae729425baf71abfdcf8a510e"

# TheSportsDB.com API (free key is "1")
SPORTSDB_API_KEY = "1"
SPORTSDB_REAL_MADRID_ID = "133728"

REAL_MADRID_TEAM_ID = 86
ADMIN_ID = 830653176
SUPER_ADMIN_IDS = {ADMIN_ID}
from zoneinfo import ZoneInfo
from datetime import timezone, timedelta

try:
    TZ = ZoneInfo("Asia/Tashkent")
except Exception:
    # fallback (UTC+5)
    TZ = timezone(timedelta(hours=5))

TZ_NAME = "Asia/Tashkent"
CHECK_INTERVAL = 100  # 15 daqiqa
