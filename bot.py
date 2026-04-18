import asyncio
import aiohttp
import json
from datetime import datetime, timedelta
from typing import cast, Optional, TypedDict, Any, Callable, Awaitable
from aiogram import Bot, Dispatcher, types
from aiogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    KeyboardButton,
)
from aiogram.utils import executor
from aiogram.contrib.fsm_storage.memory import MemoryStorage
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters.state import State, StatesGroup
from aiogram.dispatcher.middlewares import BaseMiddleware

import config
from adim import build_admin_approval_keyboard, build_rerequest_keyboard
from admin_panel import register_admin, broadcast_scheduler_loop
from flood_control import (
    safe_answer_callback,
    safe_edit_reply_markup,
    safe_edit_text,
    safe_send_message,
    supervised_task,
)
from regist import (
    user_exists,
    save_user,
    init_db,
    get_approval_status,
    set_approval_status,
    set_pending_request,
    get_requested_at,
    get_user,
    touch_last_seen,
    get_api_cache,
    set_api_cache,
    log_event,
    is_banned,
    set_subscription,
    get_subscribed_ids,
    get_setting,
    log_broadcast_click,
    upsert_user_next_match_cache,
    get_user_next_match_cache,
    user_reminder_was_sent,
    mark_user_reminder_sent,
    set_setting,
)

WAITING_TEXT = (
    "Sizga xizmat olib borilishi uchun @OcoderX tomonidan beriladigan [xizmat ruxsati]ni kuting"
)

REREQUEST_COOLDOWN = timedelta(hours=2)

# FSM States
class RegistrationState(StatesGroup):
    waiting_for_contact = State()

# Bot va Dispatcher
storage = MemoryStorage()
bot = Bot(token=config.BOT_TOKEN, parse_mode="HTML")
dp = Dispatcher(bot, storage=storage)


class ActivityMiddleware(BaseMiddleware):
    async def on_process_message(self, message: types.Message, data: dict):
        try:
            touch_last_seen(message.from_user.id)
            if message.text and message.text.startswith("/"):
                log_event(message.from_user.id, "command", message.text.split()[0])
        except Exception:
            pass

    async def on_process_callback_query(self, callback_query: types.CallbackQuery, data: dict):
        try:
            touch_last_seen(callback_query.from_user.id)
            if callback_query.data:
                log_event(callback_query.from_user.id, "callback", callback_query.data[:64])
        except Exception:
            pass


dp.middleware.setup(ActivityMiddleware())
register_admin(dp, bot)


def main_menu_keyboard() -> InlineKeyboardMarkup:
    keyboard = InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        InlineKeyboardButton(text=" O'tgan o'yin", callback_data="dash:last"), # pyright: ignore
    )
    keyboard.add(
        InlineKeyboardButton(text="⚽ Kelayotgan o'yin", callback_data="dash:next"), # pyright: ignore
    )
    # Left: La Liga (PD) | Right: Champions League (CL)
    keyboard.add(  # pyright: ignore
        InlineKeyboardButton(text="🇪🇸 LL o'tgan o'yin", callback_data="dash:last:PD"),  # pyright: ignore[reportArgumentType]
        InlineKeyboardButton(text="🏆 CHL o'tgan o'yin", callback_data="dash:last:CL"),  # pyright: ignore[reportArgumentType]
        InlineKeyboardButton(text="🇪🇸 La kelasi o'yin", callback_data="dash:next:PD"),  # pyright: ignore[reportArgumentType]
        InlineKeyboardButton(text="🏆 CHL kelasi o'yin", callback_data="dash:next:CL"),  # pyright: ignore[reportArgumentType]
        InlineKeyboardButton(text="🇪🇸 La Liga jadvali", callback_data="dash:standings:PD"),  # pyright: ignore[reportArgumentType]
        InlineKeyboardButton(text="🏆 CHL jadvali", callback_data="dash:standings:CL"),  # pyright: ignore[reportArgumentType]
        InlineKeyboardButton(text="🇪🇸 LL so'ngi 5 o'yin", callback_data="dash:recent:PD"),  # pyright: ignore[reportArgumentType]
        InlineKeyboardButton(text="🏆 CHL so'ngi 5 o'yin", callback_data="dash:recent:CL"),  # pyright: ignore[reportArgumentType]
        InlineKeyboardButton(text="🇪🇸 LL kelasi 5 o'yin", callback_data="dash:calendar:PD"),  # pyright: ignore[reportArgumentType]
        InlineKeyboardButton(text="🏆 CHL kelasi 5 o'yin", callback_data="dash:calendar:CL"),  # pyright: ignore[reportArgumentType]
    )
    keyboard.add(InlineKeyboardButton(text="🏃 Jamoa tarkibi", callback_data="dash:squad")) # pyright: ignore
    return keyboard


def _format_remaining(delta: timedelta) -> str:
    total_seconds = int(delta.total_seconds())
    if total_seconds <= 0:
        return "0 daqiqa"
    days = total_seconds // 86400
    hours = (total_seconds % 86400) // 3600
    minutes = (total_seconds % 3600) // 60
    parts: list[str] = []
    if days:
        parts.append(f"{days} kun")
    if hours or days:
        parts.append(f"{hours} soat")
    parts.append(f"{minutes} daqiqa")
    return " ".join(parts)


def _dashboard_kb(*, reminder_on: bool, match_id: Optional[int] = None) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(
        InlineKeyboardButton(  # pyright: ignore[reportArgumentType]
            text=cast(str, f"🔔 Eslatma: {'ON' if reminder_on else 'OFF'}"),
            callback_data=cast(str, "dash:rem:toggle"),
        ),
    )
    kb.add(
        InlineKeyboardButton(  # pyright: ignore
            text=cast(str, "👥 Tarkiblar"),
            callback_data=cast(str, f"dash:lineup:next:{match_id}" if match_id else "dash:lineup:next"),
        )
    )
    kb.add(
        InlineKeyboardButton(  # pyright: ignore
            text=cast(str, "⚔️ O'zaro o'yinlar"),
            callback_data=cast(str, f"dash:h2h:{match_id}" if match_id else "dash:h2h"),
        )
    )
    kb.add(
        InlineKeyboardButton(  # pyright: ignore[reportArgumentType]
            text=cast(str, "⬅️ Orqaga"),
            callback_data=cast(str, "back_to_start"),
        )
    )
    return kb


def _format_next_match_dashboard(match: Optional[dict[str, Any]], *, reminder_on: bool, standings: Optional[dict] = None, h2h: Optional[dict] = None) -> str:
    if not match:
        return "⚠️ Hozircha kelgusi o‘yin topilmadi. Keyinroq urinib ko‘ring."

    home = ((match.get("homeTeam") or {}).get("name") or "").strip()
    away = ((match.get("awayTeam") or {}).get("name") or "").strip()
    rm_home = "Real Madrid" in home
    rm_away = "Real Madrid" in away
    if rm_home:
        title = f"Real Madrid vs {away or '—'}"
    elif rm_away:
        title = f"Real Madrid vs {home or '—'}"
    else:
        title = f"{home or '—'} vs {away or '—'}"

    comp = ((match.get("competition") or {}).get("name") or "—").strip()
    comp = comp.replace("Primera Division", "La Liga")

    venue = (match.get("venue") or match.get("stadium") or "—").strip()

    try:
        start_dt = datetime.fromisoformat(match["utcDate"].replace("Z", "+00:00")).astimezone(config.TZ)
        start_str = start_dt.strftime("%Y-%m-%d %H:%M")
        remaining = _format_remaining(start_dt - datetime.now(config.TZ))
    except Exception:
        start_str = "—"
        remaining = "—"

    # Turnirdagi o'rinlarni aniqlash
    pos_text = ""
    if standings:
        rm_pos = "?"
        opp_pos = "?"
        opp_name = away if rm_home else home
        for st in standings.get("standings", []):
            if st.get("type") == "TOTAL":
                for row in st.get("table", []):
                    t_name = row.get("team", {}).get("name", "")
                    if "Real Madrid" in t_name:
                        rm_pos = row.get("position")
                    if opp_name in t_name or t_name in opp_name:
                        opp_pos = row.get("position")
        pos_text = f"\n📊 <b>Turnirdagi o'rin</b>: RM ({rm_pos}-o'rin) vs Raqib ({opp_pos}-o'rin)"

    # H2H qisqacha
    h2h_text = ""
    if h2h:
        agg = h2h.get("aggregates", {})
        
        rm_wins = 0
        draws = 0
        opp_wins = 0
        
        h2h_home = agg.get("homeTeam") or {}
        h2h_away = agg.get("awayTeam") or {}

        # Determine which object is for Real Madrid and get stats
        if "Real Madrid" in h2h_home.get("name", ""):
            rm_wins = h2h_home.get("wins", 0)
            draws = h2h_home.get("draws", 0)
            opp_wins = h2h_away.get("wins", 0)
        elif "Real Madrid" in h2h_away.get("name", ""):
            rm_wins = h2h_away.get("wins", 0)
            draws = h2h_away.get("draws", 0)
            opp_wins = h2h_home.get("wins", 0)
        else:
            # Fallback if name matching fails, at least get draws
            draws = h2h_home.get("draws", 0)

        h2h_text = (
            f"\n⚔️ <b>O'zaro o'yinlar</b>: {agg.get('numberOfMatches', 0)} ta o'yin\n"
            f"✅ RM: {rm_wins} | 🤝 Durang: {draws} | ❌ Raqib: {opp_wins}"
        )

    manual_extra_line = ""
    manual_extra_json = get_setting("manual_next_match_extra_json", "")
    if manual_extra_json:
        try:
            extra = json.loads(manual_extra_json)
            manual_opponent = (extra.get("opponent") or "").strip()
            if manual_opponent:
                manual_extra_line = f"\n🆚 Manual: {manual_opponent}"
        except Exception:
            pass

    return (
        f"⚽ <b>Keyingi o‘yin</b>: {title}\n\n"
        f"🕒 <b>Boshlanish vaqti</b>: {start_str} (Toshkent vaqti bilan)\n"
        f"⏳ <b>Qolgan vaqt</b>: {remaining}\n"
        f"🏆 <b>Musobaqa</b>: {comp}\n"
        f"📍 <b>Stadion</b>: {venue}\n"
        f"🔔 <b>Eslatma holati</b>: {'ON' if reminder_on else 'OFF'}"
        f"{pos_text}"
        f"{h2h_text}"
        f"{manual_extra_line}"
    )


def _format_last_match_dashboard(match: Optional[dict[str, Any]], full_details: Optional[dict] = None) -> str:
    if not match:
        return "⚠️ O'tgan o'yin ma'lumotlari topilmadi."

    home = ((match.get("homeTeam") or {}).get("name") or "").strip()
    away = ((match.get("awayTeam") or {}).get("name") or "").strip()
    
    # football-data.org score structure: score -> fullTime -> home/away
    score_obj = match.get("score") or {}
    if "fullTime" in score_obj:
        score_home = score_obj["fullTime"].get("home")
        score_away = score_obj["fullTime"].get("away")
    else:
        score_home = score_obj.get("home")
        score_away = score_obj.get("away")
    
    if score_home is None: score_home = "?"
    if score_away is None: score_away = "?"

    comp = ((match.get("competition") or {}).get("name") or "—").strip()
    
    utc_date = match.get("utcDate")
    if utc_date:
        dt = datetime.fromisoformat(utc_date.replace("Z", "+00:00")).astimezone(config.TZ)
        date = dt.strftime("%Y-%m-%d")
    else:
        date = match.get("date") or "—"
    
    venue = match.get("venue") or "—"

    # MVP va To'purarlar (full_details dan)
    extra_info = ""
    # MOTM from admin
    if match.get("id"):
        motm_player = get_setting(f"motm_last_match_{match['id']}")
        if motm_player:
            extra_info += f"\n\n🏆 <b>Eng yaxshi o'yinchi:</b> {motm_player}"

    if full_details:
        scorers = []
        for goal in full_details.get("goals", []):
            player = goal.get("scorer", {}).get("name", "Noma'lum")
            scorers.append(f"⚽ {player}")
        if scorers:
            extra_info += "\n\n🎯 <b>Gollar:</b>\n" + "\n".join(scorers)
 
    return (
        f"🏁 <b>O'tgan o'yin</b>\n\n"
        f"🆚 <b>{home} {score_home} : {score_away} {away}</b>\n"
        f"🏆 {comp}\n"
        f"📅 {date}\n"
        f"📍 {venue}"
        f"{extra_info}"
    )


def _format_standings(data: Optional[dict[str, Any]], comp_name: str = "Jadval") -> str:
    if not data or "standings" not in data:
        return "⚠️ Jadval ma'lumotlari topilmadi."

    lines = [f"🏆 <b>{comp_name}</b>\n"]
    
    for st in data["standings"]:
        if st.get("type") != "TOTAL":
            continue
            
        group = st.get("group")
        if group:
            lines.append(f"<b>{group.replace('_', ' ')}</b>")
            
        table = st.get("table", [])
        if not table:
            continue

        lines.append(f"{'#':<2} {'Jamoa':<14} {'O':<2} {'X':<2}")
        lines.append("-" * 24)

        for row in table:
            pos = row.get("position", 0)
            team = row.get("team") or {}
            team_name = team.get("shortName") or team.get("name") or "N/A"
            
            # Nomlarni qisqartirish
            team_name = team_name.replace("Real Madrid CF", "Real Madrid")
            
            points = row.get("points", 0)
            played = row.get("playedGames", 0)
            
            icon = ""
            if "Real Madrid" in (team.get("name") or ""):
                team_name = f"<b>{team_name}</b>"
                icon = "👑"
            
            lines.append(f"{pos:<2} {team_name:<14} {played:<2} {points:<2} {icon}")
        lines.append("")

    return "\n".join(lines)


def _format_next_matches(matches: Optional[list[dict[str, Any]]]) -> str:
    if not matches:
        return "⚠️ Taqvim topilmadi."

    lines = ["📅 <b>Real Madrid Taqvim</b>\n"]
    for m in matches:
        home = m["homeTeam"]["shortName"] or m["homeTeam"]["name"]
        away = m["awayTeam"]["shortName"] or m["awayTeam"]["name"]
        comp = (m.get("competition") or {}).get("name", "—")
        comp = comp.replace("Primera Division", "La Liga").replace("UEFA Champions League", "UCL")
        
        try:
            dt = datetime.fromisoformat(m["utcDate"].replace("Z", "+00:00")).astimezone(config.TZ)
            date_str = dt.strftime("%d.%m %H:%M")
        except Exception:
            date_str = m["utcDate"][:10]
            
        lines.append(f"▫️ {date_str} | {home} - {away} (<i>{comp}</i>)")
    
    return "\n".join(lines)


def _format_h2h(data: Optional[dict[str, Any]]) -> str:
    if not data or "aggregates" not in data:
        return "⚠️ O'zaro o'yinlar tarixi topilmadi."

    agg = data["aggregates"]
    home = agg.get("homeTeam", {}).get("name", "Mezbon")
    away = agg.get("awayTeam", {}).get("name", "Mehmon")

    lines = [f"⚔️ <b>O'zaro o'yinlar: {home} vs {away}</b>"]
    lines.append(f"🔢 Jami o'yinlar: {agg.get('numberOfMatches')}")
    lines.append(f"⚽ Jami gollar: {agg.get('totalGoals')}\n")

    matches = data.get("matches", [])[:5]
    rm_wins = 0
    draws = 0
    rm_losses = 0
    if matches:
        lines.append("📅 <b>Oxirgi 5 uchrashuv:</b>")
        for m in matches:
            m_home = m["homeTeam"]["name"]
            m_away = m["awayTeam"]["name"]
            score = m.get("score", {}).get("fullTime", {})
            sh, sa = score.get("home", 0), score.get("away", 0)
            
            # Real Madrid natijasini aniqlash
            res_icon = "🟡"
            is_rm_home = "Real Madrid" in m_home
            if sh == sa:
                res_icon = "🟡"
                draws += 1
            elif (is_rm_home and sh > sa) or (not is_rm_home and sa > sh):
                res_icon = "🟢"
                rm_wins += 1
            else:
                res_icon = "🔴"
                rm_losses += 1
            
            date_str = m["utcDate"][:10]
            lines.append(f"{res_icon} {date_str}: {sh}:{sa}")
        lines.append("\n🟢 G'alaba | 🟡 Durang | 🔴 Mag'lubiyat\n")

    if matches:
        lines.append(f"📊 <b>Oxirgi {len(matches)} o'yin statistikasi:</b>")
        lines.append(f"🟢 G'alabalar: {rm_wins}")
        lines.append(f"🟡 Duranglar: {draws}")
        lines.append(f"🔴 Mag'lubiyatlar: {rm_losses}")

    return "\n".join(lines)


def _format_top_scorers(data: Optional[dict[str, Any]], comp_name: str = "To'purarlar") -> str:
    if not data or "scorers" not in data:
        return "⚠️ Ma'lumot topilmadi."
    
    scorers = data["scorers"]
    if not scorers:
        return "⚠️ Ro'yxat bo'sh."
        
    lines = [f"⚽ <b>{comp_name}</b>\n"]
    for idx, player_data in enumerate(scorers, 1):
        player = player_data.get("player", {})
        team = player_data.get("team", {})
        goals = player_data.get("goals", 0)
        assists = player_data.get("assists")
        
        p_name = player.get("name", "N/A")
        t_name = team.get("shortName") or team.get("name") or ""
        
        # Real Madrid o'yinchilarini qalin qilib ko'rsatish
        if "Real Madrid" in (team.get("name") or ""):
            p_name = f"<b>{p_name}</b>"
        
        assist_part = f" (+{assists})" if assists else ""
        lines.append(f"{idx}. {p_name} ({t_name}) — <b>{goals}</b>{assist_part}")
        
    return "\n".join(lines)


def _format_squad(data: Optional[dict[str, Any]]) -> str:
    if not data or "squad" not in data:
        return "⚠️ Tarkib ma'lumotlari topilmadi."

    team_name = data.get("name", "Real Madrid")
    squad = data.get("squad", [])
    coach = data.get("coach")
    lines = [f"🏃 <b>{team_name} Tarkibi</b>"]

    if coach and coach.get("name"):
        lines.append(f"👨‍🏫 <b>Murabbiy:</b> {coach.get('name')}\n")
    else:
        lines.append("")  # Add a newline

    # Kengaytirilgan pozitsiya mappingi
    position_map = {
        "Goalkeeper": "🧤 Darvozabonlar",
        "Defence": "🛡 Himoyachilar", "Defender": "🛡 Himoyachilar", "Centre-Back": "🛡 Himoyachilar",
        "Right-Back": "🛡 Himoyachilar", "Left-Back": "🛡 Himoyachilar",
        "Midfield": "⚙️ Yarim himoyachilar", "Midfielder": "⚙️ Yarim himoyachilar",
        "Defensive Midfield": "⚙️ Yarim himoyachilar", "Central Midfield": "⚙️ Yarim himoyachilar",
        "Attacking Midfield": "⚙️ Yarim himoyachilar",
        "Attack": "🚀 Hujumchilar", "Attacker": "🚀 Hujumchilar", "Forward": "🚀 Hujumchilar",
        "Centre-Forward": "🚀 Hujumchilar", "Right Winger": "🚀 Hujumchilar",
        "Left Winger": "🚀 Hujumchilar", "Offence": "🚀 Hujumchilar",
    }

    def _add_player_groups_to_lines(player_list: list[dict], target_lines: list[str]):
        """Helper to format and append player groups to a list of lines."""
        if not player_list:
            return

        players_by_group = { "🧤 Darvozabonlar": [], "🛡 Himoyachilar": [], "⚙️ Yarim himoyachilar": [], "🚀 Hujumchilar": [] }
        unmapped_players = []
        for p in player_list:
            position = p.get("position")
            position_key = position if isinstance(position, str) else ""
            group = position_map.get(position_key)
            if group: players_by_group[group].append(p)
            else: unmapped_players.append(p)

        group_order = ["🧤 Darvozabonlar", "🛡 Himoyachilar", "⚙️ Yarim himoyachilar", "🚀 Hujumchilar"]
        for group_name in group_order:
            players = players_by_group[group_name]
            if players:
                target_lines.append(f"<b>{group_name}:</b>")
                for p in sorted(players, key=lambda x: x.get("name", "")):
                    target_lines.append(f"• {p.get('name')} ({p.get('nationality')})")
                target_lines.append("")

        if unmapped_players:
            target_lines.append(f"<b>🔄 Boshqalar:</b>")
            for p in sorted(unmapped_players, key=lambda x: x.get("name", "")):
                target_lines.append(f"• {p.get('name')} ({p.get('nationality')}) - <i>{p.get('position', 'N/A')}</i>")
            target_lines.append("")

    # O'yinchilarni toifalarga ajratish
    injured_players = []
    youth_players = []
    main_squad_players = []

    for p in squad:
        # Jarohatlanganlarni (lekin diskvalifikatsiya emas) ajratib olamiz
        injury_details = p.get("injury") or {}
        if injury_details.get("type") and injury_details.get("type") != "SUSPENDED":
            injured_players.append(p)
            continue
        
        shirt_number = p.get("shirtNumber")
        # La Liga asosiy jamoa raqamlari 1-25.
        # Raqami yo'q yoki 25 dan katta bo'lganlar yoshlar/zaxira jamoasi deb hisoblanadi.
        if shirt_number is None or shirt_number > 25:
            youth_players.append(p)
            continue
            
        main_squad_players.append(p)

    # --- Asosiy tarkibni formatlash ---
    if main_squad_players:
        lines.append("👑 <b>Asosiy tarkib:</b>")
        _add_player_groups_to_lines(main_squad_players, lines)

    # --- Jarohatdagilarni formatlash ---
    if injured_players:
        lines.append(f"🚑 <b>Jarohatdagilar:</b>")
        for p in sorted(injured_players, key=lambda x: x.get("name", "")):
            injury_details = p.get("injury", {})
            injury_type = (injury_details.get("type") or "Jarohat").replace("_", " ").title()
            lines.append(f"• {p.get('name')} ({p.get('nationality')}) - <i>{injury_type}</i>")
        lines.append("")

    # --- Yoshlar jamoasini formatlash ---
    if youth_players:
        # Agar asosiy tarkib bo'lsa, alohida sarlavha qo'shamiz. Aks holda, bu asosiy ko'rinish.
        if main_squad_players:
            lines.append(f"👶 <b>Yoshlar jamoasi / Zaxira:</b>")
        _add_player_groups_to_lines(youth_players, lines)

    if not main_squad_players and not injured_players and not youth_players:
        lines.append("<i>Tarkib haqida ma'lumot yo'q.</i>\n")

    return "\n".join(lines)


def _format_recent_matches(matches: Optional[list[dict[str, Any]]], comp_name: str = "So'ngi o'yinlar") -> str:
    if not matches:
        return "⚠️ Oxirgi o'yinlar topilmadi."

    lines = [f"📅 <b>{comp_name} (So'ngi {len(matches)} o'yin)</b>\n"]
    rm_wins = 0
    draws = 0
    rm_losses = 0
    for m in matches:
        home = m["homeTeam"]["shortName"] or m["homeTeam"]["name"]
        away = m["awayTeam"]["shortName"] or m["awayTeam"]["name"]
        score_h = m["score"]["fullTime"]["home"]
        score_a = m["score"]["fullTime"]["away"]
        
        # Natija belgisini aniqlash
        res_icon = "⚪️" # Should not happen with FINISHED status
        is_home = "Real Madrid" in m["homeTeam"]["name"]
        if score_h == score_a:
            res_icon = "🟡"
            draws += 1
        elif (is_home and score_h > score_a) or (not is_home and score_a > score_h):
            res_icon = "🟢"
            rm_wins += 1
        else:
            res_icon = "🔴"
            rm_losses += 1
            
        date_str = m["utcDate"][:10]
        lines.append(f"{res_icon} {date_str}: <b>{home} {score_h}:{score_a} {away}</b>")

    lines.append("\n🟢 G'alaba | 🟡 Durang | 🔴 Mag'lubiyat\n")
    lines.append(f"📊 <b>Natijalar:</b> {rm_wins} g'alaba, {draws} durang, {rm_losses} mag'lubiyat.")
    return "\n".join(lines)


def _format_lineup(match: Optional[dict[str, Any]]) -> str:
    if not match:
        return "⚠️ Ma'lumot yo'q."
    
    home_team = match.get("homeTeam", {})
    away_team = match.get("awayTeam", {})
    
    home_name = home_team.get("name", "Home")
    away_name = away_team.get("name", "Away")
    
    def get_players(team_obj):
        lineup = team_obj.get("lineup", [])
        if not lineup:
            return []
        # Format: "1. Courtois"
        return [f"{p.get('shirtNumber', '')}. {p.get('name') or p.get('shortName') or '?'}" for p in lineup]

    home_lineup = get_players(home_team)
    away_lineup = get_players(away_team)
    
    if not home_lineup and not away_lineup:
        return "ℹ️ Tarkiblar hali e'lon qilinmagan yoki mavjud emas."

    text = f"👥 <b>Tarkiblar</b>\n\n"
    
    text += f"🏠 <b>{home_name}</b>\n"
    text += ("\n".join(home_lineup) if home_lineup else "<i>(Mavjud emas)</i>")
    text += "\n\n"
    
    text += f"🚌 <b>{away_name}</b>\n"
    text += ("\n".join(away_lineup) if away_lineup else "<i>(Mavjud emas)</i>")
        
    return text


def _format_match_title(match: Optional[dict[str, Any]]) -> str:
    if not match:
        return "Real Madrid"
    home = ((match.get("homeTeam") or {}).get("name") or "").strip()
    away = ((match.get("awayTeam") or {}).get("name") or "").strip()
    rm_home = "Real Madrid" in home
    rm_away = "Real Madrid" in away
    if rm_home:
        return f"Real Madrid vs {away or '—'}"
    if rm_away:
        return f"Real Madrid vs {home or '—'}"
    return f"{home or '—'} vs {away or '—'}"


def _format_reminder_message(
    match: Optional[dict[str, Any]],
    *,
    start_dt: datetime,
    left: str,
    offset_minutes: int,
) -> str:
    title = _format_match_title(match)
    start_str = start_dt.strftime("%Y-%m-%d %H:%M")
    comp = (((match or {}).get("competition") or {}).get("name") or "—").strip()
    comp = comp.replace("Primera Division", "La Liga")
    venue = ((match or {}).get("venue") or (match or {}).get("stadium") or "—").strip()

    if offset_minutes == 0:
        return (
            f"⚽️ <b>O'yin boshlandi!</b>\n\n"
            f"🆚 <b>{title}</b>\n"
            f"🏆 {comp}\n"
            f"📍 {venue}"
        )

    if offset_minutes >= 60 and offset_minutes % 60 == 0:
        off_label = f"{offset_minutes // 60} soat"
    else:
        off_label = f"{offset_minutes} daqiqa"

    return (
        f"⏰ <b>Eslatma</b> — {off_label} qoldi\n"
        f"⚽ <b>{title}</b>\n"
        f"🕒 {start_str} (Toshkent vaqti bilan)\n"
        f"⏳ Qolgan vaqt: {left}\n"
        f"🏆 {comp}\n"
        f"📍 Stadion: {venue}"
    )


def _format_result_notification(match: dict[str, Any]) -> str:
    home = match["homeTeam"]["name"]
    away = match["awayTeam"]["name"]
    score = match.get("score", {}).get("fullTime", {})
    sh = score.get("home", "?")
    sa = score.get("away", "?")
    comp = match.get("competition", {}).get("name", "—")
    
    return (
        f"🏁 <b>O'yin natijasi!</b>\n\n"
        f"🆚 <b>{home} {sh} : {sa} {away}</b>\n"
        f"🏆 {comp}\n"
        f"✅ O'yin yakunlandi."
    )


def _format_live_event(match: dict[str, Any], event_type: str, detail: dict) -> str:
    home = match["homeTeam"]["name"]
    away = match["awayTeam"]["name"]
    score = match.get("score", {}).get("fullTime", {})
    sh = score.get("home", 0)
    sa = score.get("away", 0)
    
    minute = detail.get("minute", "?")
    player = detail.get("player", {}).get("name") or detail.get("scorer", {}).get("name") or "Noma'lum"
    
    icon = "⚽️"
    event_text = f"GOL! ({player})"
    if event_type == "booking":
        card = "🟨" if detail.get("card") == "YELLOW" else "🟥"
        icon = card
        event_text = f"Ogohlantirish ({player})"
    elif event_type == "substitution":
        icon = "🔄"
        p_in = detail.get("playerIn", {}).get("name") or "In"
        p_out = detail.get("playerOut", {}).get("name") or "Out"
        event_text = f"Almashtirish: {p_in} ⬅️ {p_out}"

    return (
        f"{icon} <b>{minute}' {event_text}</b>\n\n"
        f"🆚 <b>{home} {sh} : {sa} {away}</b>\n"
        f"🏆 {match.get('competition', {}).get('name', '—')}"
    )


def is_approved_status(status):
    # Backwards-compatible: old DB rows may have NULL; treat as approved.
    return status in (None, "approved")


@dp.message_handler(commands=["start"], state="*")
async def start_cmd(message: types.Message, state: FSMContext):
    try:
        await state.finish()
    except Exception:
        pass
    tg_id = message.from_user.id

    if is_banned(tg_id):
        await message.answer("🚫 Siz ban qilingansiz. Admin bilan bog‘laning @OcoderXbot.")
        return
    
    # Agar ro'yxatda bo'lsa
    if user_exists(tg_id):
        status = get_approval_status(tg_id)
        if is_approved_status(status):
            await message.answer(
                "Real Madrid botiga xush kelibsiz!", reply_markup=main_menu_keyboard()
            )
        elif status == "rejected":
            await message.answer(
                "❌ Ruxsat so`rovi @OcoderX tomonidan rad etildi.\nQayta ruxsat so‘rovi yuborish uchun quyidagi tugmani bosing.",
                reply_markup=build_rerequest_keyboard(),
            )
        else:
            await message.answer(WAITING_TEXT, reply_markup=build_rerequest_keyboard())
    else:
        # Contact so'rash
        keyboard = ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)  # pyright: ignore[reportArgumentType]
        keyboard.add(KeyboardButton(text="📞 Kontaktni ulashish", request_contact=True))  # pyright: ignore[reportArgumentType]
        await message.answer("👋 Ro`yxatdan o`tish uchun avval iltimos, o'zingizning telefon raqamingizni ulashing:", reply_markup=keyboard)
        await RegistrationState.waiting_for_contact.set()

@dp.message_handler(content_types=types.ContentType.CONTACT, state="*")
async def get_contact(message: types.Message, state: FSMContext):
    tg_id = message.from_user.id
    contact = message.contact
    phone_number = contact.phone_number
    first_name = contact.first_name or message.from_user.first_name or "Foydalanuvchi"
    username = message.from_user.username or "No username"
    
    # Agar state yo'qolib qolgan bo'lsa ham kontakt yuborilsa,
    # qayta ro'yxatdan o'tkazib yubormaslik uchun avval tekshiramiz.
    if user_exists(tg_id):
        try:
            await state.finish()
        except Exception:
            pass
        status = get_approval_status(tg_id)
        if is_approved_status(status):
            await message.answer("Siz allaqachon ro'yxatdan o'tgansiz. /start")
        elif status == "rejected":
            await message.answer(
                "❌ Ruxsat so`rovi @OcoderX tomonidan rad etildi.\nQayta ruxsat so‘rovi yuborish uchun quyidagi tugmani bosing.",
                reply_markup=build_rerequest_keyboard(),
            )
        else:
            await message.answer(WAITING_TEXT, reply_markup=build_rerequest_keyboard())
        return

    # Bazaga saqlash
    ok = save_user(tg_id, first_name, username, phone_number)

    try:
        await state.finish()
    except Exception:
        pass

    if not ok:
        await message.answer("Siz allaqachon ro'yxatdan o'tgansiz. /start")
        return

    await message.answer("✅ Ro'yxatdan o'tdingiz!", reply_markup=ReplyKeyboardRemove())  # pyright: ignore[reportArgumentType]
    await message.answer(WAITING_TEXT, reply_markup=build_rerequest_keyboard())

    admin_text = (
        "🆕 Yangi ro'yxatdan o'tish\n"
        f"👤 Ism: {first_name}\n"
        f'🔗 Username: @{username if username != "No username" else "yo‘q"}\n'
        f"📞 Telefon: {phone_number}\n"
        f"🆔 TG ID: {tg_id}"
    )
    await safe_send_message(
        bot,
        config.ADMIN_ID,
        admin_text,
        reply_markup=build_admin_approval_keyboard(tg_id),
        tag="admin:new_user",
    )

@dp.message_handler(state=RegistrationState.waiting_for_contact)
async def invalid_contact(message: types.Message):
    await message.answer("❌ Iltimos, kontaktni tugma orqali ulashing!")


@dp.callback_query_handler(lambda c: c.data == "user:rerequest")
async def rerequest_access_handler(callback_query: types.CallbackQuery):
    tg_id = callback_query.from_user.id
    if not user_exists(tg_id):
        await safe_answer_callback(callback_query, "Avval ro'yxatdan o'ting: /start", show_alert=True)
        return

    status = get_approval_status(tg_id)
    if is_approved_status(status):
        await safe_answer_callback(callback_query, "Sizda ruxsat bor. /start", show_alert=True)
        return

    last_requested_at = get_requested_at(tg_id)
    if last_requested_at is not None:
        remaining = REREQUEST_COOLDOWN - (datetime.now() - last_requested_at)
        if remaining.total_seconds() > 0:
            total_minutes = int(remaining.total_seconds() // 60)
            hours = total_minutes // 60
            minutes = total_minutes % 60
            await safe_answer_callback(
                callback_query,
                f"Siz avval so'rov jo'natgansiz. Iltimos {hours} soat {minutes} daqiqadan so'ng urinib ko'ring!",
                show_alert=True,
            )
            return

    set_pending_request(tg_id)
    await safe_answer_callback(callback_query, "So'rov yuborildi", show_alert=False)
    await safe_send_message(
        bot,
        tg_id,
        WAITING_TEXT,
        reply_markup=build_rerequest_keyboard(),
        tag="user:rerequest_wait",
    )

    user_row = get_user(tg_id)
    first_name = (
        user_row[2]
        if user_row and len(user_row) > 2 and user_row[2]
        else (callback_query.from_user.first_name or "Foydalanuvchi")
    )
    username = (
        user_row[3]
        if user_row and len(user_row) > 3 and user_row[3]
        else (callback_query.from_user.username or "No username")
    )
    phone_number = (
        user_row[4]
        if user_row and len(user_row) > 4 and user_row[4]
        else "Noma'lum"
    )

    admin_text = (
        "🔁 Qayta ruxsat so'rovi\n"
        f"👤 Ism: {first_name}\n"
        f'🔗 Username: @{username if username != "No username" else "yo‘q"}\n'
        f"📞 Telefon: {phone_number}\n"
        f"🆔 TG ID: {tg_id}"
    )
    await safe_send_message(
        bot,
        config.ADMIN_ID,
        admin_text,
        reply_markup=build_admin_approval_keyboard(tg_id),
        tag="admin:rerequest",
    )


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("admin:"))
async def admin_decision_handler(callback_query: types.CallbackQuery):
    if callback_query.from_user.id != config.ADMIN_ID:
        await safe_answer_callback(callback_query, "Siz admin emassiz", show_alert=True)
        return

    parts = (callback_query.data or "").split(":")
    if len(parts) != 3:
        await safe_answer_callback(callback_query, "Noto‘g‘ri buyruq", show_alert=True)
        return

    action, tg_id_str = parts[1], parts[2]
    try:
        target_tg_id = int(tg_id_str)
    except ValueError:
        await safe_answer_callback(callback_query, "Noto‘g‘ri ID", show_alert=True)
        return

    await safe_answer_callback(callback_query, "Bajarilmoqda...")

    try:
        if action == "approve":
            set_approval_status(target_tg_id, "approved", decided_by=config.ADMIN_ID)
            try:
                await safe_send_message(
                    bot,
                    target_tg_id,
                    "✅ Ruxsat berildi. Endi bot xizmatidan foydalanishingiz mumkin.",
                    reply_markup=main_menu_keyboard(),
                    tag="admin:approve_user",
                )
            except Exception as e:
                await safe_send_message(
                    bot,
                    config.ADMIN_ID,
                    f"⚠️ Userga xabar yuborilmadi (TG ID: {target_tg_id}). Xatolik: {e}",
                    tag="admin:approve_error",
                )

            try:
                await safe_edit_text(
                    callback_query.message,
                    (callback_query.message.text or "") + "\n\n✅ Tasdiqlandi",
                    tag="admin:approve_edit",
                )
                await safe_edit_reply_markup(callback_query.message, tag="admin:approve_rm_kb")
            except Exception:
                pass

            await safe_send_message(
                bot, config.ADMIN_ID, f"✅ Ruxsat berildi: {target_tg_id}", tag="admin:approve_confirm"
            )
            return

        if action == "reject":
            set_approval_status(target_tg_id, "rejected", decided_by=config.ADMIN_ID)
            try:
                await safe_send_message(
                    bot,
                    target_tg_id,
                    "❌ Ruxsat rad etildi.\nRuxsat so'rovi qayta yuborish uchun tugmani bosing.\n\nRuxsatni kuting.",
                    reply_markup=build_rerequest_keyboard(),
                    tag="admin:reject_user",
                )
            except Exception as e:
                await safe_send_message(
                    bot,
                    config.ADMIN_ID,
                    f"⚠️ Userga xabar yuborilmadi (TG ID: {target_tg_id}). Xatolik: {e}",
                    tag="admin:reject_error",
                )

            try:
                await safe_edit_text(
                    callback_query.message,
                    (callback_query.message.text or "") + "\n\n❌ Rad etildi",
                    tag="admin:reject_edit",
                )
                await safe_edit_reply_markup(callback_query.message, tag="admin:reject_rm_kb")
            except Exception:
                pass

            await safe_send_message(
                bot, config.ADMIN_ID, f"❌ Ruxsat rad etildi: {target_tg_id}", tag="admin:reject_confirm"
            )
            return

        await safe_send_message(bot, config.ADMIN_ID, f"⚠️ Noma'lum amal: {action}", tag="admin:unknown_action")
    except Exception as e:
        await safe_send_message(bot, config.ADMIN_ID, f"❗ Admin handler xatolik: {e}", tag="admin:handler_crash")


@dp.callback_query_handler(lambda c: c.data and (c.data == "kelgusi_oyin" or c.data.startswith("dash:next")))
async def next_match_dashboard_handler(callback_query: types.CallbackQuery):
    if is_banned(callback_query.from_user.id):
        await safe_answer_callback(callback_query, "Siz ban qilingansiz", show_alert=True)
        return

    status = get_approval_status(callback_query.from_user.id)
    if not is_approved_status(status):
        if status == "rejected":
            await callback_query.message.answer(
                "❌ Ruxsat rad etilgan.\nQayta ruxsat so‘rovi yuboring.",
                reply_markup=build_rerequest_keyboard(),
            )
        await safe_answer_callback(callback_query, "Ruxsatni kuting", show_alert=True)
        return

    comp_code = None
    parts = callback_query.data.split(":")
    if len(parts) == 3 and parts[0] == 'dash' and parts[1] == 'next':
        comp_code = parts[2]

    async with aiohttp.ClientSession() as session:
        match = await get_next_match_cached(session, comp_code=comp_code)

        standings_comp_code = "PD"  # Default
        if match and match.get("competition"):
            # Try to get comp code from the match object for more accuracy
            standings_comp_code = match["competition"].get("code") or standings_comp_code

        standings = await get_standings_cached(session, standings_comp_code)
        h2h = await get_h2h_cached(session, match["id"]) if match and match.get("id") else None

        # Cache snapshot for this user so reminders can be sent without hitting API.
        try:
            if match and match.get("id") and match.get("utcDate"):
                payload = {
                    "id": match.get("id"),
                    "utcDate": match.get("utcDate"),
                    "homeTeam": {"name": ((match.get("homeTeam") or {}).get("name") or "")},
                    "awayTeam": {"name": ((match.get("awayTeam") or {}).get("name") or "")},
                    "competition": {"name": ((match.get("competition") or {}).get("name") or "")},
                    "venue": match.get("venue") or match.get("stadium") or "",
                }
                upsert_user_next_match_cache(
                    callback_query.from_user.id,
                    int(match.get("id") or 0),
                    str(match.get("utcDate")),
                    json.dumps(payload, ensure_ascii=False),
                )
        except Exception:
            pass
        reminder_on = callback_query.from_user.id in subscribers
        text = _format_next_match_dashboard(match, reminder_on=reminder_on, standings=standings, h2h=h2h)
        match_id = match.get("id") if match else None
        await safe_edit_text(
            callback_query.message,
            text,
            reply_markup=_dashboard_kb(reminder_on=reminder_on, match_id=match_id),
            tag="dash:next",
        )
    await safe_answer_callback(callback_query)


@dp.callback_query_handler(lambda c: c.data and (c.data == "dash:last" or c.data.startswith("dash:last:")))
async def last_match_dashboard_handler(callback_query: types.CallbackQuery):
    if is_banned(callback_query.from_user.id):
        await safe_answer_callback(callback_query, "Siz ban qilingansiz", show_alert=True)
        return

    status = get_approval_status(callback_query.from_user.id)
    if not is_approved_status(status):
        await safe_answer_callback(callback_query, "Ruxsatni kuting", show_alert=True)
        return

    comp_code = None
    if callback_query.data.count(":") == 2:
        comp_code = callback_query.data.split(":")[-1]

    async with aiohttp.ClientSession() as session:
        if comp_code:
            matches = await fetch_recent_matches(session, limit=1, comp_code=comp_code)
            match = matches[0] if matches else None
        else:
            match = await fetch_last_match(session)
        
        full_details = await fetch_match_by_id(session, match["id"]) if match else None
        text = _format_last_match_dashboard(match, full_details=full_details)
        
        kb = InlineKeyboardMarkup()
        kb.add(InlineKeyboardButton(text="👥 Tarkiblar", callback_data="dash:lineup:last"))  # pyright: ignore
        kb.add(InlineKeyboardButton(text="⬅️ Orqaga", callback_data="back_to_start"))  # pyright: ignore
        
        await safe_edit_text(callback_query.message, text, reply_markup=kb, tag="dash:last")
    await safe_answer_callback(callback_query)


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("dash:standings:"))
async def standings_dashboard_handler(callback_query: types.CallbackQuery):
    if is_banned(callback_query.from_user.id):
        await safe_answer_callback(callback_query, "Siz ban qilingansiz", show_alert=True)
        return

    status = get_approval_status(callback_query.from_user.id)
    if not is_approved_status(status):
        await safe_answer_callback(callback_query, "Ruxsatni kuting", show_alert=True)
        return

    comp_code = callback_query.data.split(":")[-1].upper()
    comp_name = "La Liga" if comp_code == "PD" else "Champions League"

    async with aiohttp.ClientSession() as session:
        data = await get_standings_cached(session, comp_code)
        text = _format_standings(data, comp_name)
        
        kb = InlineKeyboardMarkup()
        kb.add(InlineKeyboardButton(text="⬅️ Orqaga", callback_data="back_to_start"))  # pyright: ignore
        
        await safe_edit_text(callback_query.message, text, reply_markup=kb, tag="dash:standings")
    await safe_answer_callback(callback_query)


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("dash:scorers:"))
async def scorers_dashboard_handler(callback_query: types.CallbackQuery):
    if is_banned(callback_query.from_user.id):
        await safe_answer_callback(callback_query, "Siz ban qilingansiz", show_alert=True)
        return

    status = get_approval_status(callback_query.from_user.id)
    if not is_approved_status(status):
        await safe_answer_callback(callback_query, "Ruxsatni kuting", show_alert=True)
        return

    comp_code = callback_query.data.split(":")[-1].upper()
    comp_name = "La Liga To'purarlari" if comp_code == "PD" else "CL To'purarlari"

    async with aiohttp.ClientSession() as session:
        data = await get_top_scorers_cached(session, comp_code)
        text = _format_top_scorers(data, comp_name)
        
        kb = InlineKeyboardMarkup()
        kb.add(InlineKeyboardButton(text="⬅️ Orqaga", callback_data="back_to_start"))  # pyright: ignore
        
        await safe_edit_text(callback_query.message, text, reply_markup=kb, tag="dash:scorers")
    await safe_answer_callback(callback_query)


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("dash:calendar:"))
async def calendar_dashboard_handler(callback_query: types.CallbackQuery):
    if is_banned(callback_query.from_user.id):
        await safe_answer_callback(callback_query, "Siz ban qilingansiz", show_alert=True)
        return

    status = get_approval_status(callback_query.from_user.id)
    if not is_approved_status(status):
        await safe_answer_callback(callback_query, "Ruxsatni kuting", show_alert=True)
        return

    comp_code = callback_query.data.split(":")[-1]

    async with aiohttp.ClientSession() as session:
        matches = await fetch_next_matches(session, limit=5, comp_code=comp_code)
        text = _format_next_matches(matches)
        
        kb = InlineKeyboardMarkup()
        kb.add(InlineKeyboardButton(text="⬅️ Orqaga", callback_data="back_to_start"))  # pyright: ignore
        
        await safe_edit_text(callback_query.message, text, reply_markup=kb, tag="dash:calendar")
    await safe_answer_callback(callback_query)


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("dash:h2h"))
async def h2h_dashboard_handler(callback_query: types.CallbackQuery):
    if is_banned(callback_query.from_user.id):
        await safe_answer_callback(callback_query, "Siz ban qilingansiz", show_alert=True)
        return

    status = get_approval_status(callback_query.from_user.id)
    if not is_approved_status(status):
        await safe_answer_callback(callback_query, "Ruxsatni kuting", show_alert=True)
        return

    parts = callback_query.data.split(":")
    match_id = None
    if len(parts) == 3:
        try:
            match_id = int(parts[2])
        except (ValueError, IndexError):
            pass

    async with aiohttp.ClientSession() as session:
        if not match_id:
            # Fallback for old button or direct call
            match = await get_next_match_cached(session)
            if not match or not match.get("id"):
                await safe_answer_callback(callback_query, "Keyingi o'yin topilmadi", show_alert=True)
                return
            match_id = match["id"]

        data = await get_h2h_cached(session, match_id)
        text = _format_h2h(data)
        
        kb = InlineKeyboardMarkup()
        kb.add(InlineKeyboardButton(text="⬅️ Orqaga", callback_data="dash:next"))  # pyright: ignore
        
        await safe_edit_text(callback_query.message, text, reply_markup=kb, tag="dash:h2h")
    await safe_answer_callback(callback_query)


@dp.callback_query_handler(lambda c: c.data == "dash:squad")
async def squad_dashboard_handler(callback_query: types.CallbackQuery):
    if is_banned(callback_query.from_user.id):
        await safe_answer_callback(callback_query, "Siz ban qilingansiz", show_alert=True)
        return

    status = get_approval_status(callback_query.from_user.id)
    if not is_approved_status(status):
        await safe_answer_callback(callback_query, "Ruxsatni kuting", show_alert=True)
        return

    async with aiohttp.ClientSession() as session:
        data = await get_squad_cached(session)
        text = _format_squad(data)
        
        kb = InlineKeyboardMarkup()
        kb.add(InlineKeyboardButton(text="⬅️ Orqaga", callback_data="back_to_start"))  # pyright: ignore
        
        await safe_edit_text(callback_query.message, text, reply_markup=kb, tag="dash:squad")
    await safe_answer_callback(callback_query)


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("dash:recent:"))
async def recent_matches_dashboard_handler(callback_query: types.CallbackQuery):
    if is_banned(callback_query.from_user.id):
        await safe_answer_callback(callback_query, "Siz ban qilingansiz", show_alert=True)
        return

    status = get_approval_status(callback_query.from_user.id)
    if not is_approved_status(status):
        await safe_answer_callback(callback_query, "Ruxsatni kuting", show_alert=True)
        return

    comp_code = callback_query.data.split(":")[-1]
    comp_name = "La Liga" if comp_code == "PD" else "Champions League"

    async with aiohttp.ClientSession() as session:
        matches = await fetch_recent_matches(session, comp_code=comp_code)
        text = _format_recent_matches(matches, comp_name=comp_name)
        
        kb = InlineKeyboardMarkup()
        kb.add(InlineKeyboardButton(text="⬅️ Orqaga", callback_data="back_to_start"))  # pyright: ignore
        
        await safe_edit_text(callback_query.message, text, reply_markup=kb, tag="dash:recent")
    await safe_answer_callback(callback_query)


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("dash:lineup:"))
async def lineup_dashboard_handler(callback_query: types.CallbackQuery):
    if is_banned(callback_query.from_user.id):
        await safe_answer_callback(callback_query, "Siz ban qilingansiz", show_alert=True)
        return

    status = get_approval_status(callback_query.from_user.id)
    if not is_approved_status(status):
        await safe_answer_callback(callback_query, "Ruxsatni kuting", show_alert=True)
        return
    
    parts = callback_query.data.split(":")
    # Expected formats: dash:lineup:next, dash:lineup:next:12345, dash:lineup:last
    if len(parts) < 3:
        await safe_answer_callback(callback_query)
        return

    mode = parts[2]  # 'next' or 'last'
    
    async with aiohttp.ClientSession() as session:
        match = None
        match_id = None
        if mode == "next":
            if len(parts) == 4:
                try:
                    match_id = int(parts[3])
                except (ValueError, IndexError):
                    pass
            if not match_id:
                match = await get_next_match_cached(session)
        elif mode == "last":
            match = await fetch_last_match(session)
            
        if not match_id and match:
            match_id = match.get("id")

        if not match_id:
            await safe_answer_callback(callback_query, "O'yin topilmadi", show_alert=True)
            return

        full_match = await fetch_match_by_id(session, match_id)
        
        text = _format_lineup(full_match or match)
        
        kb = InlineKeyboardMarkup()
        kb.add(InlineKeyboardButton(text="⬅️ Orqaga", callback_data=f"dash:{mode}"))  # pyright: ignore
        
        await safe_edit_text(callback_query.message, text, reply_markup=kb, tag="dash:lineup")
    
    await safe_answer_callback(callback_query)


@dp.callback_query_handler(lambda c: c.data == "dash:rem:toggle")
async def dashboard_reminder_toggle_handler(callback_query: types.CallbackQuery):
    tg_id = callback_query.from_user.id
    if is_banned(tg_id):
        await safe_answer_callback(callback_query, "Siz ban qilingansiz", show_alert=True)
        return

    status = get_approval_status(tg_id)
    if not is_approved_status(status):
        await safe_answer_callback(callback_query, "Ruxsatni kuting", show_alert=True)
        return

    reminder_on = tg_id in subscribers
    new_value = not reminder_on
    set_subscription(tg_id, new_value)
    if new_value:
        subscribers.add(tg_id)
    else:
        subscribers.discard(tg_id)

    async with aiohttp.ClientSession() as session:
        match = await get_next_match_cached(session)
        text = _format_next_match_dashboard(match, reminder_on=new_value)
        await safe_edit_text(
            callback_query.message,
            text,
            reply_markup=_dashboard_kb(reminder_on=new_value),
            tag="dash:rem_toggle",
        )
    await safe_answer_callback(callback_query, "Saqlangan")

@dp.callback_query_handler(lambda c: c.data == "back_to_start")
async def back_to_start_handler(callback_query: types.CallbackQuery):
    await safe_edit_text(
        callback_query.message,
        "Real Madrid botiga xush kelibsiz!",
        reply_markup=main_menu_keyboard(),
        tag="ui:back_to_start",
    )
    await safe_answer_callback(callback_query)


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("bc:"))
async def broadcast_click_handler(callback_query: types.CallbackQuery):
    parts = (callback_query.data or "").split(":")
    if len(parts) != 3:
        await safe_answer_callback(callback_query)
        return
    try:
        broadcast_id = int(parts[1])
        button_id = parts[2]
    except Exception:
        await safe_answer_callback(callback_query)
        return

    try:
        log_broadcast_click(broadcast_id, callback_query.from_user.id, button_id)
    except Exception:
        pass

    await safe_answer_callback(callback_query, "✅ Qabul qilindi")

subscribers = set()

CACHE_TTL_SECONDS = 60  # 1 daqiqa

async def get_from_cache_or_fetch(key: str, fetch_func: Callable[[], Awaitable[Optional[Any]]]) -> Optional[Any]:
    """Generic function to get data from DB cache or fetch from API."""
    # 1. Check DB cache
    cached_row = get_api_cache(key)
    if cached_row:
        try:
            data_json, ts_str = cached_row
            cached_ts = datetime.fromisoformat(ts_str)
            if (datetime.now() - cached_ts).total_seconds() < CACHE_TTL_SECONDS:
                return json.loads(data_json)
        except Exception as e:
            print(f"Cache read error for key {key}: {e}")

    # 2. Fetch new data
    data = await fetch_func()

    # 3. Save to cache if successful
    if data:
        try:
            set_api_cache(key, json.dumps(data, ensure_ascii=False))
        except Exception as e:
            print(f"Cache write error for key {key}: {e}")

    return data




class _NextMatchCache(TypedDict):
    ts: Optional[datetime]
    match: Optional[dict[str, Any]]


class _GenericCache(TypedDict):
    ts: Optional[datetime]
    data: Any


async def get_squad_cached(session):
    key = "v2:squad"
    return await get_from_cache_or_fetch(
        key,
        lambda: fetch_squad(session)
    )

async def get_top_scorers_cached(session, comp_code="PD"):
    key = f"v2:scorers:{comp_code}"
    return await get_from_cache_or_fetch(
        key,
        lambda: fetch_top_scorers(session, comp_code)
    )

async def get_standings_cached(session, comp_code="PD"):
    key = f"v2:standings:{comp_code}"
    return await get_from_cache_or_fetch(
        key,
        lambda: fetch_standings(session, comp_code)
    )

async def get_next_match_cached(session, comp_code: Optional[str] = None) -> Optional[dict]:
    """Fetches the next match, either overall or for a specific competition, using DB cache."""
    if comp_code:
        key = f"v2:match:next:{comp_code}"
        # The fetch function returns a list of matches, we cache the list
        matches = await get_from_cache_or_fetch(
            key,
            lambda: fetch_next_matches(session, limit=1, comp_code=comp_code)
        )
        return matches[0] if matches else None
    else:
        key = "v2:match:next:overall"
        # This fetch function returns a single match object
        return await get_from_cache_or_fetch(
            key,
            lambda: fetch_next_match(session)
        )

async def get_h2h_cached(session, match_id):
    key = f"v2:h2h:{match_id}"
    return await get_from_cache_or_fetch(
        key,
        lambda: fetch_h2h(session, match_id)
    )

async def fetch_next_match(session):
    # football-data.org API
    url = f"https://api.football-data.org/v4/teams/{config.REAL_MADRID_TEAM_ID}/matches"
    params = {"status": "SCHEDULED", "limit": 1}
    headers = {"X-Auth-Token": config.FOOTBALL_DATA_TOKEN}

    try:
        async with session.get(url, params=params, headers=headers) as r:
            if r.status == 200:
                data = await r.json()
                matches = data.get("matches", [])
                if matches:
                    return matches[0]
    except Exception as e:
        print(f"Error fetching next match: {e}")
    return None


async def fetch_standings(session, comp_code="PD"):
    url = f"https://api.football-data.org/v4/competitions/{comp_code}/standings"
    headers = {"X-Auth-Token": config.FOOTBALL_DATA_TOKEN}
    try:
        async with session.get(url, headers=headers) as r:
            if r.status == 200:
                return await r.json()
    except Exception as e:
        print(f"Error fetching standings: {e}")
    return None


async def fetch_top_scorers(session, comp_code="PD"):
    url = f"https://api.football-data.org/v4/competitions/{comp_code}/scorers"
    params = {"limit": 10}
    headers = {"X-Auth-Token": config.FOOTBALL_DATA_TOKEN}
    try:
        async with session.get(url, params=params, headers=headers) as r:
            if r.status == 200:
                return await r.json()
    except Exception as e:
        print(f"Error fetching scorers: {e}")
    return None


async def fetch_next_matches(session, limit=5, comp_code=None):
    url = f"https://api.football-data.org/v4/teams/{config.REAL_MADRID_TEAM_ID}/matches"
    params = {"status": "SCHEDULED", "limit": limit}
    headers = {"X-Auth-Token": config.FOOTBALL_DATA_TOKEN}
    if comp_code:
        params["competitions"] = comp_code
    try:
        async with session.get(url, params=params, headers=headers) as r:
            if r.status == 200:
                data = await r.json()
                return data.get("matches", [])
    except Exception as e:
        print(f"Error fetching next matches: {e}")
    return []


async def fetch_h2h(session, match_id):
    url = f"https://api.football-data.org/v4/matches/{match_id}/head2head"
    headers = {"X-Auth-Token": config.FOOTBALL_DATA_TOKEN}
    try:
        async with session.get(url, headers=headers) as r:
            if r.status == 200:
                return await r.json()
    except Exception as e:
        print(f"Error fetching H2H: {e}")
    return None


async def fetch_squad(session):
    # Jamoa tarkibi uchun football-data.org dan foydalanish
    url = f"https://api.football-data.org/v4/teams/{config.REAL_MADRID_TEAM_ID}"
    headers = {"X-Auth-Token": config.FOOTBALL_DATA_TOKEN}
    try:
        async with session.get(url, headers=headers) as r:
            if r.status == 200:
                data = await r.json()
                # Javob to'g'ridan-to'g'ri jamoa ob'ektini o'z ichiga oladi, unda tarkib ro'yxati mavjud.
                return data
    except Exception as e:
        print(f"Error fetching squad from football-data.org: {e}")
    return None


async def fetch_recent_matches(session, limit=5, comp_code=None):
    url = f"https://api.football-data.org/v4/teams/{config.REAL_MADRID_TEAM_ID}/matches"
    params = {"status": "FINISHED", "limit": limit}
    headers = {"X-Auth-Token": config.FOOTBALL_DATA_TOKEN}
    if comp_code:
        params["competitions"] = comp_code
    try:
        async with session.get(url, params=params, headers=headers) as r:
            if r.status == 200:
                data = await r.json()
                return data.get("matches", [])
    except Exception as e:
        print(f"Error fetching recent matches: {e}")
    return None


async def fetch_last_match(session):
    # football-data.org API
    url = f"https://api.football-data.org/v4/teams/{config.REAL_MADRID_TEAM_ID}/matches"
    # status=FINISHED, limit=10 (to be safe), then take the last one
    params = {"status": "FINISHED", "limit": 10}
    headers = {"X-Auth-Token": config.FOOTBALL_DATA_TOKEN}

    try:
        async with session.get(url, params=params, headers=headers) as r:
            if r.status == 200:
                data = await r.json()
                matches = data.get("matches", [])
                if matches:
                    # API returns matches sorted by date (oldest -> newest), so take the last one
                    return matches[-1]
    except Exception as e:
        print(f"Error fetching last match: {e}")
    return None


async def fetch_match_by_id(session, match_id):
    url = f"https://api.football-data.org/v4/matches/{match_id}"
    headers = {"X-Auth-Token": config.FOOTBALL_DATA_TOKEN}
    try:
        async with session.get(url, headers=headers) as r:
            if r.status == 200:
                return await r.json()
    except Exception as e:
        print(f"Error fetching match details: {e}")
    return None


def format_match(m):
    utc_dt = datetime.fromisoformat(
        m["utcDate"].replace("Z", "+00:00")
    ).astimezone(config.TZ)

    return (
        f"⚽️ <b>Real Madrid o‘yini</b>\n"
        f"🆚 {m['homeTeam']['name']} — {m['awayTeam']['name']}\n"
        f"🕒 {utc_dt.strftime('%Y-%m-%d %H:%M')} (Toshkent vaqti bilan)"
    )


async def notifier_loop():
    # Load last notified ID from DB to persist across restarts
    last_id = get_setting("last_notified_match_id")
    async with aiohttp.ClientSession() as session:
        while True:
            try:
                match = await get_next_match_cached(session)
                if match:
                    match_id = str(match["id"])
                    if match_id != last_id:
                        text = format_match(match)
                        for chat_id in subscribers:
                            await safe_send_message(bot, chat_id, text, tag="notify:next_match")
                        last_id = match_id
                        set_setting("last_notified_match_id", last_id)
            except Exception as e:
                print("Notifier error:", e)

            await asyncio.sleep(config.CHECK_INTERVAL)


async def live_event_notifier_loop():
    async with aiohttp.ClientSession() as session:
        while True:
            try:
                url = f"https://api.football-data.org/v4/teams/{config.REAL_MADRID_TEAM_ID}/matches"
                params = {"status": "IN_PLAY"}
                headers = {"X-Auth-Token": config.FOOTBALL_DATA_TOKEN}
                
                async with session.get(url, params=params, headers=headers) as r:
                    if r.status == 200:
                        data = await r.json()
                        matches = data.get("matches", [])
                        for m in matches:
                            m_id = str(m["id"])
                            # Batafsil ma'lumot olish (gollar, kartochkalar uchun)
                            full_match = await fetch_match_by_id(session, m_id)
                            if not full_match:
                                continue
                            
                            seen_key = f"seen_events_{m_id}"
                            seen_events = json.loads(get_setting(seen_key, "[]"))
                            new_events = []

                            # Gollar
                            for goal in full_match.get("goals", []):
                                ev_id = f"goal_{goal.get('minute')}_{goal.get('scorer', {}).get('id')}"
                                if ev_id not in seen_events:
                                    text = _format_live_event(full_match, "goal", goal)
                                    new_events.append((ev_id, text))

                            # Kartochkalar
                            for booking in full_match.get("bookings", []):
                                ev_id = f"card_{booking.get('minute')}_{booking.get('player', {}).get('id')}"
                                if ev_id not in seen_events:
                                    text = _format_live_event(full_match, "booking", booking)
                                    new_events.append((ev_id, text))

                            # Almashtirishlar
                            for sub in full_match.get("substitutions", []):
                                ev_id = f"sub_{sub.get('minute')}_{sub.get('playerIn', {}).get('id')}"
                                if ev_id not in seen_events:
                                    text = _format_live_event(full_match, "substitution", sub)
                                    new_events.append((ev_id, text))

                            if new_events:
                                for ev_id, msg in new_events:
                                    for chat_id in subscribers:
                                        await safe_send_message(bot, chat_id, msg, tag="notify:live_event")
                                    seen_events.append(ev_id)
                                set_setting(seen_key, json.dumps(seen_events))

                            # Hisob o'zgarganini ham tekshirib qo'yamiz (zaxira sifatida)
                            score = m.get("score", {}).get("fullTime", {})
                            set_setting(f"live_score_{m_id}", f"{score.get('home', 0)}-{score.get('away', 0)}")

            except Exception as e:
                print("Live event notifier error:", e)

            # API limitini tejash uchun 60-80 soniya kutish
            await asyncio.sleep(70)


async def result_notifier_loop():
    # Persist last notified result ID
    last_res_id = get_setting("last_notified_result_id")
    async with aiohttp.ClientSession() as session:
        while True:
            try:
                match = await fetch_last_match(session)
                if match:
                    match_id = str(match["id"])
                    if match_id != last_res_id:
                        text = _format_result_notification(match)
                        for chat_id in subscribers:
                            await safe_send_message(bot, chat_id, text, tag="notify:result")
                        last_res_id = match_id
                        set_setting("last_notified_result_id", last_res_id)
            except Exception as e:
                print("Result Notifier error:", e)

            await asyncio.sleep(config.CHECK_INTERVAL)


async def reminder_loop():
    OFFSETS_MINUTES = (180, 60, 20, 0)  # 0 = o'yin boshlanganda
    while True:
        try:
            enabled = get_setting("reminders_enabled", "1")
            if str(enabled) != "1":
                await asyncio.sleep(10)
                continue

            now = datetime.now(config.TZ)
            for tg_id in list(subscribers):
                row = get_user_next_match_cache(tg_id)
                if not row:
                    continue
                match_id, start_ts, payload_json, _cached_at = row
                if not match_id or not start_ts:
                    continue
                try:
                    start_dt = datetime.fromisoformat(str(start_ts).replace("Z", "+00:00")).astimezone(config.TZ)
                except Exception:
                    continue

                if now >= start_dt:
                    continue

                match_payload = None
                try:
                    match_payload = json.loads(payload_json) if payload_json else None
                except Exception:
                    match_payload = None

                for off_min in OFFSETS_MINUTES:
                    if user_reminder_was_sent(tg_id, match_id, off_min):
                        continue
                    remind_at = start_dt - timedelta(minutes=int(off_min))

                    # O'yin boshlanishidan oldin va boshlanganda xabar yuborish logikasi
                    in_window = False
                    if off_min > 0:
                        in_window = now >= remind_at and now < start_dt
                    else:  # off_min == 0
                        in_window = now >= start_dt and now < start_dt + timedelta(minutes=2)

                    if in_window:
                        left = _format_remaining(start_dt - now)
                        text = _format_reminder_message(
                            match_payload,
                            start_dt=start_dt,
                            left=left,
                            offset_minutes=int(off_min),
                        )
                        await safe_send_message(bot, tg_id, text, tag=f"reminder:{off_min}m")
                        mark_user_reminder_sent(tg_id, match_id, off_min)
        except Exception as e:
            print("Reminder error:", e)

        await asyncio.sleep(20)


@dp.message_handler(commands=["sub"])
async def sub_cmd(message: types.Message):
    if is_banned(message.from_user.id):
        await message.answer("🚫 Siz ban qilingansiz.")
        return
    status = get_approval_status(message.from_user.id)
    if not is_approved_status(status):
        await message.answer("Ruxsatni kuting")
        return
    set_subscription(message.from_user.id, True)
    subscribers.add(message.from_user.id)
    await message.answer("✅ Obuna yoqildi")


@dp.message_handler(commands=["unsub"])
async def unsub_cmd(message: types.Message):
    set_subscription(message.from_user.id, False)
    try:
        subscribers.discard(message.from_user.id)
    except Exception:
        pass
    await message.answer("🔕 Obuna o‘chirildi")


@dp.message_handler(commands=["next"])
async def next_cmd(message: types.Message):
    if is_banned(message.from_user.id):
        await message.answer("🚫 Siz ban qilingansiz.")
        return
    status = get_approval_status(message.from_user.id)
    if not is_approved_status(status):
        await message.answer("Ruxsatni kuting")
        return
    async with aiohttp.ClientSession() as session:
        match = await get_next_match_cached(session)
        if match:
            await message.answer(format_match(match))


async def on_startup(_):
    init_db()
    global subscribers
    subscribers = get_subscribed_ids()
    supervised_task(notifier_loop, name="notifier_loop")
    supervised_task(live_event_notifier_loop, name="live_event_notifier_loop")
    supervised_task(result_notifier_loop, name="result_notifier_loop")
    supervised_task(reminder_loop, name="reminder_loop")
    supervised_task(lambda: broadcast_scheduler_loop(bot), name="broadcast_scheduler_loop")


if __name__ == "__main__":
    try:
        executor.start_polling(dp, skip_updates=True, on_startup=on_startup)
    except Exception as e:
        if (
            hasattr(e, "__class__")
            and e.__class__.__name__ == "TerminatedByOtherGetUpdates"
        ) or (
            "Terminated by other getupdates request" in str(e)
        ):
            print("\n[ERROR] Bot terminated: Another instance is already running. Please close all other bot sessions and run only one instance at a time.\n")
        else:
            raise
