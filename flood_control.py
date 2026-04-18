# pyright: reportArgumentType=false
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional, TypeVar

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.exceptions import (
    BotBlocked,
    ChatNotFound,
    MessageNotModified,
    RetryAfter,
    TelegramAPIError,
)

log = logging.getLogger(__name__)

T = TypeVar("T")


@dataclass(frozen=True)
class RateLimitConfig:
    # Conservative defaults to avoid floods; tune if needed.
    global_qps: float = 20.0
    per_chat_qps: float = 1.0


class RateLimiter:
    def __init__(self, cfg: RateLimitConfig):
        self._global_interval = 1.0 / max(cfg.global_qps, 1.0)
        self._per_chat_interval = 1.0 / max(cfg.per_chat_qps, 0.2)
        self._lock = asyncio.Lock()
        self._global_next = 0.0
        self._chat_next: dict[int, float] = {}
        self._ops = 0

    async def wait(self, chat_id: int) -> None:
        now = time.monotonic()
        async with self._lock:
            self._ops += 1
            g_next = self._global_next
            c_next = self._chat_next.get(chat_id, 0.0)

            wait_for = max(g_next - now, c_next - now, 0.0)
            scheduled = now + wait_for

            self._global_next = scheduled + self._global_interval
            self._chat_next[chat_id] = scheduled + self._per_chat_interval

            # Occasionally clean up old per-chat entries.
            if self._ops % 2000 == 0 and len(self._chat_next) > 2000:
                cutoff = now - 60.0
                self._chat_next = {k: v for k, v in self._chat_next.items() if v >= cutoff}

        if wait_for > 0:
            await asyncio.sleep(wait_for)


limiter = RateLimiter(RateLimitConfig())


async def _retryable_call(
    fn: Callable[[], Awaitable[T]],
    *,
    max_retries: int = 4,
    tag: str = "",
) -> Optional[T]:
    backoff = 0.6
    for attempt in range(max_retries):
        try:
            return await fn()
        except RetryAfter as e:
            sleep_for = float(getattr(e, "timeout", 1.0)) + 0.5
            log.warning("RetryAfter%s: sleep %.2fs", f" [{tag}]" if tag else "", sleep_for)
            await asyncio.sleep(sleep_for)
        except (BotBlocked, ChatNotFound):
            return None
        except MessageNotModified:
            return None
        except TelegramAPIError as e:
            log.warning("TelegramAPIError%s: %s", f" [{tag}]" if tag else "", e)
            return None
        except Exception as e:
            log.exception("Unexpected send error%s: %s", f" [{tag}]" if tag else "", e)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 1.8, 6.0)
    return None


async def safe_send_message(
    bot: Bot,
    chat_id: int,
    text: str,
    *,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    parse_mode: Optional[str] = None,
    disable_web_page_preview: Optional[bool] = None,
    tag: str = "",
) -> Any:
    await limiter.wait(int(chat_id))
    return await _retryable_call(
        lambda: bot.send_message(
            chat_id,
            text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
            disable_web_page_preview=disable_web_page_preview,
        ),
        tag=tag or f"send_message:{chat_id}",
    )


async def safe_send_photo(
    bot: Bot,
    chat_id: int,
    photo: str,
    *,
    caption: str = "",
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    tag: str = "",
) -> Any:
    await limiter.wait(int(chat_id))
    return await _retryable_call(
        lambda: bot.send_photo(chat_id, photo, caption=caption, reply_markup=reply_markup),
        tag=tag or f"send_photo:{chat_id}",
    )


async def safe_send_poll(
    bot: Bot,
    chat_id: int,
    question: str,
    options: list[str],
    *,
    is_anonymous: bool = True,
    allows_multiple_answers: bool = False,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    tag: str = "",
) -> Any:
    await limiter.wait(int(chat_id))
    return await _retryable_call(
        lambda: bot.send_poll(
            chat_id,
            question,
            options,
            is_anonymous=is_anonymous,
            allows_multiple_answers=allows_multiple_answers,
            reply_markup=reply_markup,
        ),
        tag=tag or f"send_poll:{chat_id}",
    )


async def safe_edit_text(
    message: Any,
    text: str,
    *,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    parse_mode: Optional[str] = None,
    tag: str = "",
) -> Any:
    # Editing doesn't count towards chat send rate as strictly, but still hits Telegram API limits.
    try:
        chat_id = getattr(getattr(message, "chat", None), "id", None)
        if chat_id is not None:
            await limiter.wait(int(chat_id))
    except Exception:
        pass
    return await _retryable_call(
        lambda: message.edit_text(text, reply_markup=reply_markup, parse_mode=parse_mode),
        tag=tag or "edit_text",
    )


async def safe_edit_reply_markup(message: Any, *, reply_markup: Any = None, tag: str = "") -> Any:
    try:
        chat_id = getattr(getattr(message, "chat", None), "id", None)
        if chat_id is not None:
            await limiter.wait(int(chat_id))
    except Exception:
        pass
    return await _retryable_call(
        lambda: message.edit_reply_markup(reply_markup=reply_markup),
        tag=tag or "edit_reply_markup",
    )


async def safe_answer_callback(callback_query: Any, text: str = "", *, show_alert: bool = False, tag: str = "") -> Any:
    try:
        from_id = getattr(getattr(callback_query, "from_user", None), "id", None)
        if from_id is not None:
            await limiter.wait(int(from_id))
    except Exception:
        pass
    return await _retryable_call(
        lambda: callback_query.answer(text or None, show_alert=show_alert),
        tag=tag or "answer_callback",
    )


def supervised_task(
    coro_factory: Callable[[], Awaitable[None]],
    *,
    name: str,
    restart_delay: float = 2.0,
) -> "asyncio.Task[None]":
    async def _runner():
        while True:
            try:
                await coro_factory()
            except Exception as e:
                log.exception("Task crashed (%s): %s", name, e)
                await asyncio.sleep(restart_delay)

    return asyncio.create_task(_runner(), name=name)
