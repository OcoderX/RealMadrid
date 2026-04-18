from datetime import datetime, timedelta
import config


def get_next_match_info(match):
    """
    Returns formatted info about the next match:
    - Date/time (Toshkent vaqti)
    - Time left until match
    - Opponent
    - League/competition
    """
    if not match:
        return "Hozircha rejalashtirilgan o'yinlar yo'q."

    utc_dt = datetime.fromisoformat(match["utcDate"].replace("Z", "+00:00")).astimezone(config.TZ)
    now = datetime.now(config.TZ)
    time_left = utc_dt - now
    days, seconds = time_left.days, time_left.seconds
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    time_left_str = (
        f"{days} kun, {hours} soat, {minutes} daqiqa"
        if time_left.total_seconds() > 0
        else "Boshlanmoqda yoki tugagan"
    )

    home = match['homeTeam']['name']
    away = match['awayTeam']['name']
    league = match.get('competition', {}).get('name', 'Nomaʼlum liga')

    return (
        f"⚽️ <b>Kelgusi o'yin</b>\n"
        f"🆚 {home} — {away}\n"
        f"🏆 {league}\n"
        f"🕒 {utc_dt.strftime('%Y-%m-%d %H:%M')} (Toshkent vaqti bilan)\n"
        f"⏳ O'yingacha {time_left_str} qoldi"
    )
