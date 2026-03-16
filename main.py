"""
KinoBot (Telegram) — SQLite3 (kinobot.db)

Kerakli ENV:
  BOT_TOKEN=...          # BotFather token
  OWNER_ID=8269...       # asosiy admin user_id

Ixtiyoriy ENV:
  ADMIN_IDS=111,222      # qo'shimcha adminlar (vergul bilan)
  DB_PATH=kinobot.db     # DB yo'li

.env bilan:
  1) `.env.example` -> `.env` qilib ko'chiring
  2) `pip install -U python-dotenv` (ixtiyoriy)
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import re
import sqlite3
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from aiogram import Bot, Dispatcher, F, Router
try:
    # aiogram >= 3.7.0
    from aiogram.client.default import DefaultBotProperties  # type: ignore
except Exception:  # noqa: BLE001
    DefaultBotProperties = None  # type: ignore
from aiogram.enums import ChatMemberStatus, ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

# Optional: load variables from `.env` (if python-dotenv installed)
with suppress(Exception):
    from dotenv import load_dotenv  # type: ignore

    load_dotenv()

# -----------------------------
# Config
# -----------------------------

DB_PATH = Path(os.getenv("DB_PATH") or Path(__file__).with_name("kinobot.db"))

# Main menu buttons
BTN_STATS = "📊 Statistika"
BTN_BROADCAST = "📨 Xabar yuborish"
BTN_MOVIES = "🎬 Kinolar"
BTN_CHANNELS = "🔒 Kanallar"
BTN_ADMINS = "👮 Adminlar"
BTN_SETTINGS = "⚙️ Sozlamalar"
BTN_BACK = "◀️ Orqaga"
BTN_MANAGE = "🖥 Boshqaruv"

# Broadcast
BTN_BC_ADD_BUTTONS = "🎛 Tugma qo'shish"
BTN_BC_START = "✅ Yuborishni boshlash"
BTN_BC_CANCEL = "❌ Bekor qilish"
BTN_SKIP = "⏭ O'tkazib yuborish"

# Movies
BTN_MOV_UPLOAD = "📤 Kino yuklash"
BTN_MOV_EDIT = "📝 Kino tahrirlash"
BTN_MOV_DELETE = "🗑 Kino o'chirish"
BTN_MOV_SET_TITLE = "✏️ Nomini o'zgartirish"
BTN_MOV_REPLACE_FILE = "🔁 Faylni almashtirish"
BTN_MOV_TOGGLE_PREMIUM = "🔒 Premium holatini almashtirish"
BTN_MOV_DEL_THIS = "🗑 Shu kinoni o'chirish"

# Channels
BTN_CH_ADD = "➕ Kanal qo'shish"
BTN_CH_LIST = "📋 Ro'yxat"

# Admins
BTN_ADM_ADD = "➕ Admin qo'shish"
BTN_ADM_REMOVE = "➖ Adminni o'chirish"
BTN_ADM_LIST = "📋 Adminlar ro'yxati"

# Settings -> Payments
BTN_PAYMENTS = "💳 To'lov tizimlar"
BTN_PAY_AUTO = "⚡ Avtomatik to'lov tizimlari"
BTN_PAY_SIMPLE = "📝 Oddiy to'lov tizimlari"
BTN_PAY_ADD = "➕ To'lov tizimi qo'shish"
BTN_PAY_APIKEY = "🔑 API Key kiritish"

# Settings -> Premium
BTN_PREMIUM = "⚙️ Premium"
BTN_TARIFF_ADD = "➕ Tarif qo'shish"
BTN_PREMIUM_USER_MANAGE = "👤 Premium boshqarish"

BUTTON_RE = re.compile(r"\[([^\]|]{1,64})\|([^\]]{1,256})\]")


# -----------------------------
# Utils
# -----------------------------


def now_ts() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def normalize_code(text: str) -> str:
    code = (text or "").strip().replace(" ", "")
    return code.upper()


def esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""), quote=False)


def user_mention(user: Any) -> str:
    if not user:
        return esc("Do'stim")
    name = getattr(user, "first_name", None) or getattr(user, "full_name", None) or getattr(user, "username", None)
    name = str(name or "Do'stim")
    uid = getattr(user, "id", None)
    if uid:
        return f'<a href="tg://user?id={int(uid)}">{esc(name)}</a>'
    return esc(name)


def welcome_text(user: Any) -> str:
    return f"👋 Assalomu alaykum {user_mention(user)} botimizga xush kelibsiz.\n🎬 Kino kodini yuboring..."


def parse_id_list(raw: str | None) -> list[int]:
    if not raw:
        return []
    out: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        with suppress(ValueError):
            val = int(part)
            if val not in out:
                out.append(val)
    return out


def format_progress_bar(done: int, total: int, width: int = 10) -> tuple[str, float]:
    if total <= 0:
        return ("░" * width, 0.0)
    ratio = min(max(done / total, 0.0), 1.0)
    filled = int(round(ratio * width))
    filled = min(max(filled, 0), width)
    bar = ("█" * filled) + ("░" * (width - filled))
    return (bar, ratio * 100.0)


def parse_buttons(text: str) -> list[dict[str, str]]:
    text = (text or "").strip()
    matches = BUTTON_RE.findall(text)
    if not matches:
        raise ValueError("Tugma topilmadi")
    buttons: list[dict[str, str]] = []
    for label, url in matches:
        label = label.strip()
        url = url.strip()
        if not label or not url:
            continue
        if url.startswith("@"):
            url = f"https://t.me/{url[1:]}"
        if url.startswith("t.me/"):
            url = f"https://{url}"
        if not (url.startswith("http://") or url.startswith("https://")):
            raise ValueError("Link http/https yoki t.me bilan boshlanishi kerak.")
        if "t.me" in url and not url.startswith(("http://t.me", "https://t.me")):
            raise ValueError("t.me linki noto'g'ri.")
        buttons.append({"text": label, "url": url})
    if not buttons:
        raise ValueError("Tugmalar bo'sh")
    return buttons


def build_url_keyboard(buttons: list[dict[str, str]] | None) -> InlineKeyboardMarkup | None:
    if not buttons:
        return None
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for b in buttons:
        row.append(InlineKeyboardButton(text=b["text"], url=b["url"]))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


# -----------------------------
# DB (SQLite3) - async wrappers
# -----------------------------


def _db_connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def _db_init_sync() -> None:
    conn = _db_connect()
    with conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id     INTEGER PRIMARY KEY,
                username    TEXT,
                first_name  TEXT,
                last_name   TEXT,
                joined_at   TEXT NOT NULL,
                last_active TEXT NOT NULL,
                is_blocked  INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_users_joined_at ON users(joined_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_users_last_active ON users(last_active)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS admins (
                user_id         INTEGER PRIMARY KEY,
                added_at        TEXT NOT NULL,
                added_by        INTEGER,
                is_active       INTEGER NOT NULL DEFAULT 1,
                is_owner        INTEGER NOT NULL DEFAULT 0,
                can_stats       INTEGER NOT NULL DEFAULT 1,
                can_broadcast   INTEGER NOT NULL DEFAULT 1,
                can_movies      INTEGER NOT NULL DEFAULT 1,
                can_channels    INTEGER NOT NULL DEFAULT 1,
                can_admins      INTEGER NOT NULL DEFAULT 1,
                can_settings    INTEGER NOT NULL DEFAULT 1,
                can_premium     INTEGER NOT NULL DEFAULT 1
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key     TEXT PRIMARY KEY,
                value   TEXT NOT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS channels (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id     INTEGER NOT NULL UNIQUE,
                title       TEXT,
                username    TEXT,
                invite_link TEXT,
                is_required INTEGER NOT NULL DEFAULT 1,
                is_active   INTEGER NOT NULL DEFAULT 1,
                added_by    INTEGER,
                added_at    TEXT NOT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS movies (
                code         TEXT PRIMARY KEY,
                title        TEXT NOT NULL,
                file_id      TEXT NOT NULL,
                file_type    TEXT NOT NULL,
                premium_only INTEGER NOT NULL DEFAULT 0,
                uploaded_by  INTEGER,
                created_at   TEXT NOT NULL,
                updated_at   TEXT NOT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS movie_downloads (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id       INTEGER NOT NULL,
                code          TEXT NOT NULL,
                downloaded_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE,
                FOREIGN KEY(code) REFERENCES movies(code) ON DELETE CASCADE
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_downloads_time ON movie_downloads(downloaded_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_downloads_code ON movie_downloads(code)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS broadcasts (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                created_by          INTEGER NOT NULL,
                message_text        TEXT NOT NULL,
                buttons_json        TEXT,
                status              TEXT NOT NULL,
                total               INTEGER NOT NULL DEFAULT 0,
                sent                INTEGER NOT NULL DEFAULT 0,
                failed              INTEGER NOT NULL DEFAULT 0,
                created_at          TEXT NOT NULL,
                updated_at          TEXT NOT NULL,
                progress_chat_id    INTEGER,
                progress_message_id INTEGER
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS payments (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                name        TEXT NOT NULL,
                account     TEXT NOT NULL,
                owner_name  TEXT NOT NULL,
                is_active   INTEGER NOT NULL DEFAULT 1,
                created_at  TEXT NOT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS premium_tariffs (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                name          TEXT NOT NULL,
                duration_days INTEGER NOT NULL,
                price         INTEGER NOT NULL,
                is_active     INTEGER NOT NULL DEFAULT 0,
                created_at    TEXT NOT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS premium_users (
                user_id    INTEGER PRIMARY KEY,
                tariff_id  INTEGER,
                expires_at TEXT NOT NULL,
                added_at   TEXT NOT NULL,
                added_by   INTEGER,
                FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE,
                FOREIGN KEY(tariff_id) REFERENCES premium_tariffs(id) ON DELETE SET NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_premium_expires ON premium_users(expires_at)")

        defaults = {
            "share_links": "1",
            "auto_payment_api_key": "",
            "auto_payment_enabled": "0",
        }
        for k, v in defaults.items():
            conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)", (k, v))
    conn.close()


def _db_execute_sync(
    sql: str,
    params: tuple[Any, ...] = (),
    *,
    fetch: str | None = None,
) -> Any:
    conn = _db_connect()
    try:
        cur = conn.execute(sql, params)
        if fetch == "one":
            row = cur.fetchone()
            return dict(row) if row else None
        if fetch == "all":
            rows = cur.fetchall()
            return [dict(r) for r in rows]
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


async def db_execute(sql: str, params: tuple[Any, ...] = ()) -> int:
    return int(await asyncio.to_thread(_db_execute_sync, sql, params))


async def db_fetchone(sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
    return await asyncio.to_thread(_db_execute_sync, sql, params, fetch="one")


async def db_fetchall(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    return await asyncio.to_thread(_db_execute_sync, sql, params, fetch="all")


async def db_init(owner_id: int, extra_admin_ids: list[int]) -> None:
    await asyncio.to_thread(_db_init_sync)

    await db_execute(
        """
        INSERT INTO admins(user_id, added_at, added_by, is_owner, is_active,
                           can_stats, can_broadcast, can_movies, can_channels, can_admins, can_settings, can_premium)
        VALUES(?, ?, ?, 1, 1, 1, 1, 1, 1, 1, 1, 1)
        ON CONFLICT(user_id) DO UPDATE SET
            is_owner=1, is_active=1,
            can_stats=1, can_broadcast=1, can_movies=1, can_channels=1, can_admins=1, can_settings=1, can_premium=1
        """,
        (owner_id, now_ts(), owner_id),
    )

    for admin_id in extra_admin_ids:
        if admin_id == owner_id:
            continue
        await db_execute(
            """
            INSERT INTO admins(user_id, added_at, added_by, is_owner, is_active,
                               can_stats, can_broadcast, can_movies, can_channels, can_admins, can_settings, can_premium)
            VALUES(?, ?, ?, 0, 1, 1, 1, 1, 1, 1, 1, 1)
            ON CONFLICT(user_id) DO UPDATE SET is_active=1
            """,
            (admin_id, now_ts(), owner_id),
        )


async def touch_user(tg_user: Any) -> None:
    if not tg_user:
        return
    ts = now_ts()
    await db_execute(
        """
        INSERT INTO users(user_id, username, first_name, last_name, joined_at, last_active, is_blocked)
        VALUES(?, ?, ?, ?, ?, ?, 0)
        ON CONFLICT(user_id) DO UPDATE SET
            username=excluded.username,
            first_name=excluded.first_name,
            last_name=excluded.last_name,
            last_active=excluded.last_active,
            is_blocked=0
        """,
        (
            int(tg_user.id),
            getattr(tg_user, "username", None),
            getattr(tg_user, "first_name", None),
            getattr(tg_user, "last_name", None),
            ts,
            ts,
        ),
    )


async def get_admin(user_id: int) -> dict[str, Any] | None:
    return await db_fetchone("SELECT * FROM admins WHERE user_id=? AND is_active=1", (user_id,))


async def admin_has(admin: dict[str, Any] | None, perm: str) -> bool:
    if not admin:
        return False
    if admin.get("is_owner"):
        return True
    return bool(admin.get(perm, 0))


async def get_setting(key: str, default: str = "") -> str:
    row = await db_fetchone("SELECT value FROM settings WHERE key=?", (key,))
    return str(row["value"]) if row else default


async def set_setting(key: str, value: str) -> None:
    await db_execute(
        """
        INSERT INTO settings(key, value) VALUES(?, ?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value
        """,
        (key, value),
    )


async def get_required_channels() -> list[dict[str, Any]]:
    return await db_fetchall("SELECT * FROM channels WHERE is_active=1 AND is_required=1 ORDER BY id DESC")


async def user_is_premium(user_id: int) -> bool:
    row = await db_fetchone("SELECT 1 FROM premium_users WHERE user_id=? AND expires_at > ?", (user_id, now_ts()))
    return bool(row)


async def get_movie_by_code(code: str) -> dict[str, Any] | None:
    return await db_fetchone("SELECT * FROM movies WHERE code=?", (code,))


async def log_download(user_id: int, code: str) -> None:
    await db_execute(
        "INSERT INTO movie_downloads(user_id, code, downloaded_at) VALUES(?, ?, ?)",
        (user_id, code, now_ts()),
    )


async def set_user_blocked(user_id: int, blocked: bool) -> None:
    await db_execute("UPDATE users SET is_blocked=? WHERE user_id=?", (1 if blocked else 0, user_id))


async def check_user_subscribed(bot: Bot, user_id: int) -> bool:
    channels = await get_required_channels()
    if not channels:
        return True
    for ch in channels:
        try:
            member = await bot.get_chat_member(int(ch["chat_id"]), user_id)
            if member.status in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED):
                return False
        except TelegramBadRequest as e:
            logging.warning("get_chat_member failed: %s", e)
            continue
        except Exception as e:  # noqa: BLE001
            logging.warning("get_chat_member unexpected: %s", e)
            continue
    return True


async def build_subscribe_keyboard() -> InlineKeyboardMarkup:
    channels = await get_required_channels()
    share_links = (await get_setting("share_links", "1")) == "1"
    rows: list[list[InlineKeyboardButton]] = []
    if share_links:
        links: list[tuple[str, str]] = []
        for ch in channels:
            title = str(ch.get("title") or ch.get("username") or ch.get("chat_id"))
            link = ch.get("invite_link")
            if not link and ch.get("username"):
                link = f"https://t.me/{str(ch['username']).lstrip('@')}"
            if link:
                links.append((title, str(link)))

        if len(links) == 1:
            _, link = links[0]
            rows.append([InlineKeyboardButton(text="➕ Obuna bo'lish", url=link)])
        else:
            for title, link in links:
                rows.append([InlineKeyboardButton(text=f"➕ {title}", url=link)])
    rows.append([InlineKeyboardButton(text="✅ Tekshirish", callback_data="sub:check")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def ensure_access_or_ask_subscribe(bot: Bot, message: Message) -> bool:
    if await check_user_subscribed(bot, message.from_user.id):
        return True
    await message.answer(
        "❌ <b>Kechirasiz</b>, botimizdan foydalanish uchun ushbu kanallarga obuna bo'lishingiz kerak.\n\n"
        "✅ Obuna bo'lgach, <b>Tekshirish</b> tugmasini bosing.",
        reply_markup=await build_subscribe_keyboard(),
    )
    return False


# -----------------------------
# Keyboards (Reply)
# -----------------------------


def kb_admin_main() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_STATS), KeyboardButton(text=BTN_BROADCAST)],
            [KeyboardButton(text=BTN_MOVIES), KeyboardButton(text=BTN_CHANNELS)],
            [KeyboardButton(text=BTN_ADMINS), KeyboardButton(text=BTN_SETTINGS)],
            [KeyboardButton(text=BTN_BACK)],
        ],
        resize_keyboard=True,
        selective=True,
    )


def kb_back_only() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=BTN_BACK)]],
        resize_keyboard=True,
        selective=True,
    )


def kb_movies_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_MOV_UPLOAD)],
            [KeyboardButton(text=BTN_MOV_EDIT), KeyboardButton(text=BTN_MOV_DELETE)],
            [KeyboardButton(text=BTN_MANAGE)],
        ],
        resize_keyboard=True,
        selective=True,
    )


def kb_movie_edit_actions() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_MOV_SET_TITLE)],
            [KeyboardButton(text=BTN_MOV_REPLACE_FILE)],
            [KeyboardButton(text=BTN_MOV_TOGGLE_PREMIUM)],
            [KeyboardButton(text=BTN_MOV_DEL_THIS)],
            [KeyboardButton(text=BTN_BACK)],
        ],
        resize_keyboard=True,
        selective=True,
    )


def kb_broadcast_confirm() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_BC_ADD_BUTTONS)],
            [KeyboardButton(text=BTN_BC_START)],
            [KeyboardButton(text=BTN_BC_CANCEL)],
            [KeyboardButton(text=BTN_BACK)],
        ],
        resize_keyboard=True,
        selective=True,
    )


def kb_channels_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_CH_ADD)],
            [KeyboardButton(text=BTN_CH_LIST)],
            [KeyboardButton(text=BTN_BACK)],
        ],
        resize_keyboard=True,
        selective=True,
    )


def kb_admins_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_ADM_ADD), KeyboardButton(text=BTN_ADM_REMOVE)],
            [KeyboardButton(text=BTN_ADM_LIST)],
            [KeyboardButton(text=BTN_BACK)],
        ],
        resize_keyboard=True,
        selective=True,
    )


def btn_share_text(share_links: bool) -> str:
    return f"🔗 Ulashish (🔒 {'Ruxsat etilgan' if share_links else 'Cheklangan'})"


def kb_settings(share_links: bool) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=btn_share_text(share_links))],
            [KeyboardButton(text=BTN_PAYMENTS), KeyboardButton(text=BTN_PREMIUM)],
            [KeyboardButton(text=BTN_MANAGE)],
        ],
        resize_keyboard=True,
        selective=True,
    )


def kb_payments_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_PAY_AUTO)],
            [KeyboardButton(text=BTN_PAY_SIMPLE)],
            [KeyboardButton(text=BTN_BACK)],
        ],
        resize_keyboard=True,
        selective=True,
    )


def kb_auto_payment(enabled: bool) -> ReplyKeyboardMarkup:
    toggle_text = "✅ Yoqish" if not enabled else "❌ O'chirish"
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_PAY_APIKEY)],
            [KeyboardButton(text=toggle_text)],
            [KeyboardButton(text=BTN_BACK)],
        ],
        resize_keyboard=True,
        selective=True,
    )


def kb_simple_payment_empty() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_PAY_ADD)],
            [KeyboardButton(text=BTN_BACK)],
        ],
        resize_keyboard=True,
        selective=True,
    )


def kb_premium_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_TARIFF_ADD)],
            [KeyboardButton(text=BTN_PREMIUM_USER_MANAGE)],
            [KeyboardButton(text=BTN_BACK)],
        ],
        resize_keyboard=True,
        selective=True,
    )


def kb_skip_or_back() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=BTN_SKIP)], [KeyboardButton(text=BTN_BACK)]],
        resize_keyboard=True,
        selective=True,
    )


# -----------------------------
# States
# -----------------------------


class BroadcastStates(StatesGroup):
    waiting_text = State()
    waiting_buttons = State()
    confirm = State()


class MovieUploadStates(StatesGroup):
    waiting_file = State()
    waiting_code = State()
    waiting_title = State()
    waiting_premium = State()


class MovieEditStates(StatesGroup):
    waiting_code = State()
    choosing_action = State()
    waiting_new_title = State()
    waiting_new_file = State()


class MovieDeleteStates(StatesGroup):
    waiting_code = State()
    confirming = State()


class ChannelStates(StatesGroup):
    waiting_channel = State()
    waiting_invite = State()


class AdminStates(StatesGroup):
    waiting_add_id = State()


class PaymentStates(StatesGroup):
    waiting_name = State()
    waiting_account = State()
    waiting_owner = State()


class AutoPaymentStates(StatesGroup):
    waiting_api_key = State()


class TariffStates(StatesGroup):
    waiting_name = State()
    waiting_days = State()
    waiting_price = State()


class PremiumUserStates(StatesGroup):
    waiting_user_id = State()


# -----------------------------
# Broadcast runtime control
# -----------------------------


@dataclass
class BroadcastControl:
    pause_event: asyncio.Event
    canceled: bool = False


broadcast_controls: dict[int, BroadcastControl] = {}
broadcast_tasks: dict[int, asyncio.Task] = {}


def kb_broadcast_progress(broadcast_id: int, paused: bool) -> InlineKeyboardMarkup:
    pause_text = "▶️ Davom ettirish" if paused else "⏸ Pauza"
    pause_action = "resume" if paused else "pause"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔄 Yangilash", callback_data=f"bc:refresh:{broadcast_id}")],
            [InlineKeyboardButton(text=pause_text, callback_data=f"bc:{pause_action}:{broadcast_id}")],
            [InlineKeyboardButton(text="🗑 Xabar o'chirish", callback_data=f"bc:delete:{broadcast_id}")],
        ]
    )


def format_broadcast_info(row: dict[str, Any]) -> str:
    total = int(row.get("total") or 0)
    sent = int(row.get("sent") or 0)
    failed = int(row.get("failed") or 0)
    status = str(row.get("status") or "draft")
    created_at = row.get("created_at") or now_ts()

    if status == "sending":
        st = "🟢 Yuborilmoqda"
    elif status == "paused":
        st = "⏸ Pauzada"
    elif status == "done":
        st = "✅ Tugadi"
    elif status == "canceled":
        st = "🗑 Bekor qilindi"
    else:
        st = status

    bar, pct = format_progress_bar(sent, total, width=10)
    return (
        "📨 Xabar ma'lumotlari:\n"
        "📌 Turi: 💬 Oddiy xabar\n"
        f"⚙️ Holat: {st}\n"
        f"✅ Yuborildi: {sent} / {total} ta\n"
        f"❗ Xatolik: {failed} ta\n"
        f"⏳ Jarayon: {bar} {pct:.1f}%\n"
        f"🕐 {created_at}"
    )


async def broadcast_update_progress(bot: Bot, broadcast_id: int) -> None:
    row = await db_fetchone("SELECT * FROM broadcasts WHERE id=?", (broadcast_id,))
    if not row:
        return
    chat_id = row.get("progress_chat_id")
    msg_id = row.get("progress_message_id")
    if not chat_id or not msg_id:
        return
    paused = row.get("status") == "paused"
    with suppress(Exception):
        await bot.edit_message_text(
            format_broadcast_info(row),
            chat_id=int(chat_id),
            message_id=int(msg_id),
            reply_markup=kb_broadcast_progress(broadcast_id, paused=paused),
        )


async def run_broadcast(bot: Bot, broadcast_id: int) -> None:
    row = await db_fetchone("SELECT * FROM broadcasts WHERE id=?", (broadcast_id,))
    if not row:
        return

    buttons: list[dict[str, str]] = []
    if row.get("buttons_json"):
        with suppress(Exception):
            buttons = json.loads(row["buttons_json"]) or []
    url_kb = build_url_keyboard(buttons)

    users = await db_fetchall("SELECT user_id FROM users WHERE is_blocked=0 ORDER BY joined_at ASC")
    user_ids = [int(u["user_id"]) for u in users]

    await db_execute("UPDATE broadcasts SET total=?, updated_at=? WHERE id=?", (len(user_ids), now_ts(), broadcast_id))
    await broadcast_update_progress(bot, broadcast_id)

    control = broadcast_controls.get(broadcast_id)
    if not control:
        control = BroadcastControl(pause_event=asyncio.Event())
        control.pause_event.set()
        broadcast_controls[broadcast_id] = control

    sent = 0
    failed = 0
    last_edit = datetime.now()
    for uid in user_ids:
        if control.canceled:
            break
        await control.pause_event.wait()
        st_row = await db_fetchone("SELECT status FROM broadcasts WHERE id=?", (broadcast_id,))
        if not st_row:
            break
        if st_row["status"] == "canceled":
            control.canceled = True
            break
        if st_row["status"] == "paused":
            control.pause_event.clear()
            continue
        control.pause_event.set()

        try:
            await bot.send_message(uid, row["message_text"], reply_markup=url_kb)
            sent += 1
        except TelegramRetryAfter as e:
            await asyncio.sleep(float(e.retry_after))
            continue
        except TelegramForbiddenError:
            failed += 1
            await set_user_blocked(uid, True)
        except Exception:  # noqa: BLE001
            failed += 1

        if (sent + failed) % 10 == 0 or datetime.now() - last_edit >= timedelta(seconds=3):
            last_edit = datetime.now()
            await db_execute(
                "UPDATE broadcasts SET sent=?, failed=?, updated_at=? WHERE id=?",
                (sent, failed, now_ts(), broadcast_id),
            )
            await broadcast_update_progress(bot, broadcast_id)

    await db_execute(
        "UPDATE broadcasts SET status=?, sent=?, failed=?, updated_at=? WHERE id=?",
        ("canceled" if control.canceled else "done", sent, failed, now_ts(), broadcast_id),
    )
    await broadcast_update_progress(bot, broadcast_id)


# -----------------------------
# Router + Entrypoint (handlers below)
# -----------------------------


router = Router()
admin_ctx: dict[int, str] = {}  # "main" | "submenu"


async def show_admin_home(message: Message) -> None:
    if message.from_user:
        admin_ctx[int(message.from_user.id)] = "main"
    await message.answer(
        "👑 <b>Admin paneliga xush kelibsiz!</b>\n\n"
        f"Assalomu alaykum {user_mention(message.from_user)}.\n"
        "Quyidagilardan birini tanlang 👇",
        reply_markup=kb_admin_main(),
    )


async def show_user_home(message: Message) -> None:
    await message.answer(welcome_text(message.from_user), reply_markup=ReplyKeyboardRemove())


@router.message(Command("chat_id"))
async def cmd_chat_id(message: Message) -> None:
    await touch_user(message.from_user)
    await message.answer(
        f"🆔 <b>Chat ID</b>: <code>{message.chat.id}</code>\n"
        f"👤 <b>User ID</b>: <code>{message.from_user.id}</code>"
    )


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    await touch_user(message.from_user)

    admin = await get_admin(message.from_user.id)
    if admin:
        await show_admin_home(message)
        return

    if not await ensure_access_or_ask_subscribe(bot, message):
        return

    # Deep-link: /start CODE
    payload = ""
    if message.text:
        parts = message.text.split(maxsplit=1)
        if len(parts) == 2:
            payload = normalize_code(parts[1])
    if payload:
        await handle_movie_code(bot, message, payload)
        return

    await show_user_home(message)


@router.callback_query(F.data == "sub:check")
async def cb_sub_check(call: CallbackQuery, bot: Bot) -> None:
    if call.from_user:
        await touch_user(call.from_user)
    ok = await check_user_subscribed(bot, call.from_user.id)
    if ok:
        with suppress(Exception):
            await call.message.delete()
        await call.message.answer(welcome_text(call.from_user), reply_markup=ReplyKeyboardRemove())
        await call.answer("✅ Obuna tekshirildi!")
        return
    await call.answer("❌ Hali ham obuna emassiz.", show_alert=True)


# -----------------------------
# Admin main menu (State=None)
# -----------------------------


@router.message(StateFilter(None), F.text == BTN_BACK)
async def admin_back_to_user(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if not await get_admin(message.from_user.id):
        return
    await state.clear()
    ctx = admin_ctx.get(int(message.from_user.id), "main")
    if ctx == "main":
        await show_user_home(message)
        return
    await show_admin_home(message)


@router.message(StateFilter(None), F.text == BTN_MANAGE)
async def admin_go_home(message: Message) -> None:
    await touch_user(message.from_user)
    if not await get_admin(message.from_user.id):
        return
    await show_admin_home(message)


@router.message(StateFilter(None), F.text == BTN_STATS)
async def admin_stats(message: Message, bot: Bot) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_stats"):
        return
    admin_ctx[int(message.from_user.id)] = "submenu"

    now = datetime.now()
    ts_24 = (now - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    ts_7 = (now - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    ts_30 = (now - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")

    total_users = (await db_fetchone("SELECT COUNT(*) AS c FROM users", ()))["c"]
    active_users = (await db_fetchone("SELECT COUNT(*) AS c FROM users WHERE is_blocked=0", ()))["c"]
    blocked_users = (await db_fetchone("SELECT COUNT(*) AS c FROM users WHERE is_blocked=1", ()))["c"]

    new_24 = (await db_fetchone("SELECT COUNT(*) AS c FROM users WHERE joined_at >= ?", (ts_24,)))["c"]
    new_7 = (await db_fetchone("SELECT COUNT(*) AS c FROM users WHERE joined_at >= ?", (ts_7,)))["c"]
    new_30 = (await db_fetchone("SELECT COUNT(*) AS c FROM users WHERE joined_at >= ?", (ts_30,)))["c"]

    act_24 = (await db_fetchone("SELECT COUNT(*) AS c FROM users WHERE last_active >= ? AND is_blocked=0", (ts_24,)))["c"]
    act_7 = (await db_fetchone("SELECT COUNT(*) AS c FROM users WHERE last_active >= ? AND is_blocked=0", (ts_7,)))["c"]
    act_30 = (await db_fetchone("SELECT COUNT(*) AS c FROM users WHERE last_active >= ? AND is_blocked=0", (ts_30,)))["c"]

    dl_24 = (await db_fetchone("SELECT COUNT(*) AS c FROM movie_downloads WHERE downloaded_at >= ?", (ts_24,)))["c"]
    dl_7 = (await db_fetchone("SELECT COUNT(*) AS c FROM movie_downloads WHERE downloaded_at >= ?", (ts_7,)))["c"]
    dl_30 = (await db_fetchone("SELECT COUNT(*) AS c FROM movie_downloads WHERE downloaded_at >= ?", (ts_30,)))["c"]

    movies_count = (await db_fetchone("SELECT COUNT(*) AS c FROM movies", ()))["c"]
    premium_count = (await db_fetchone("SELECT COUNT(*) AS c FROM premium_users WHERE expires_at > ?", (now_ts(),)))["c"]

    me = await bot.get_me()
    bot_username = f"@{me.username}" if me.username else "(username yo'q)"

    text = (
        "📊 Statistika\n"
        f"• Obunachilar soni: {total_users} ta\n"
        f"• Faol obunachilar: {active_users} ta\n"
        f"• Tark etganlar: {blocked_users} ta\n\n"
        "📈 Obunachilar qo'shilishi\n"
        f"• Oxirgi 24 soat: +{new_24} obunachi\n"
        f"• Oxirgi 7 kun: +{new_7} obunachi\n"
        f"• Oxirgi 30 kun: +{new_30} obunachi\n\n"
        "📊 Faollik\n"
        f"• Oxirgi 24 soatda faol: {act_24} ta\n"
        f"• Oxirgi 7 kun faol: {act_7} ta\n"
        f"• Oxirgi 30 kun faol: {act_30} ta\n\n"
        "📩 Yuklanishlar\n"
        f"• Oxirgi 24 soat: {dl_24} ta\n"
        f"• Oxirgi 7 kun: {dl_7} ta\n"
        f"• Oxirgi 30 kun: {dl_30} ta\n\n"
        f"⭐ Premium foydalanuvchilar: {premium_count} ta\n\n"
        f"🎬 Kinolar soni: {movies_count} ta\n"
        f"🤖 {bot_username}"
    )
    await message.answer(text, reply_markup=kb_admin_main())


@router.message(StateFilter(None), F.text == BTN_BROADCAST)
async def admin_broadcast_start(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_broadcast"):
        return
    admin_ctx[int(message.from_user.id)] = "submenu"
    await state.clear()
    await state.set_state(BroadcastStates.waiting_text)
    await message.answer("📨 <b>Xabar yuborish</b>\nXabar matnini yuboring 👇", reply_markup=kb_back_only())


# -----------------------------
# Broadcast flow
# -----------------------------


@router.message(BroadcastStates.waiting_text, F.text)
async def bc_got_text(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_broadcast"):
        await state.clear()
        return
    if message.text == BTN_BACK:
        await state.clear()
        await show_admin_home(message)
        return

    text = message.text.strip()
    if not text:
        await message.answer("❗ Xabar bo'sh bo'lmasin.")
        return

    await state.update_data(bc_text=text, bc_buttons=[])
    await state.set_state(BroadcastStates.confirm)
    await message.answer(
        "📨 <b>Xabar yuborish</b>\n\n"
        "Xabar yuborishga tayyormisiz?\n\n"
        "Quyidagi tugmalar orqali xabarni sozlashingiz yoki yuborishni boshlashingiz mumkin.",
        reply_markup=kb_broadcast_confirm(),
    )


@router.message(BroadcastStates.confirm, F.text == BTN_BC_ADD_BUTTONS)
async def bc_add_buttons_prompt(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    await state.set_state(BroadcastStates.waiting_buttons)
    await message.answer(
        "🎛 <b>Tugma qo'shish</b>\n\n"
        "Tugma formatini shu tarzda yozing:\n"
        "<code>[Tugma matni|Tugma linki]</code>\n\n"
        "📝 <b>Namuna tugmalar</b>:\n"
        "• <code>[Instagram|https://instagram.com]</code>\n"
        "• <code>[Youtube|https://youtube.com][Telegram|https://t.me]</code>\n\n"
        "❗ Har bir tugma <code>[Matn|Link]</code> formatida bo'lishi kerak.\n"
        "Link <code>http</code>, <code>https</code> yoki <code>t.me</code> bilan boshlanishi kerak.",
        reply_markup=kb_skip_or_back(),
    )


@router.message(BroadcastStates.waiting_buttons, F.text)
async def bc_got_buttons(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text in (BTN_BACK, BTN_SKIP):
        await state.set_state(BroadcastStates.confirm)
        await message.answer("✅ Davom etamiz.", reply_markup=kb_broadcast_confirm())
        return

    try:
        buttons = parse_buttons(message.text)
    except ValueError as e:
        await message.answer(f"❗ Xato: {e}\n\nQayta yuboring yoki {BTN_SKIP} bosing.")
        return

    await state.update_data(bc_buttons=buttons)
    await state.set_state(BroadcastStates.confirm)
    await message.answer("✅ Tugmalar qo'shildi.", reply_markup=kb_broadcast_confirm())


@router.message(BroadcastStates.confirm, F.text.in_([BTN_BC_CANCEL, BTN_BACK]))
async def bc_cancel(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    await state.clear()
    await show_admin_home(message)


@router.message(BroadcastStates.confirm, F.text == BTN_BC_START)
async def bc_start_sending(message: Message, state: FSMContext, bot: Bot) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_broadcast"):
        await state.clear()
        return

    data = await state.get_data()
    text = str(data.get("bc_text") or "").strip()
    buttons = data.get("bc_buttons") or []
    if not text:
        await message.answer("❗ Xabar topilmadi. Qaytadan urinib ko'ring.")
        await state.clear()
        return

    await state.clear()

    ts = now_ts()
    broadcast_id = await db_execute(
        """
        INSERT INTO broadcasts(created_by, message_text, buttons_json, status, total, sent, failed, created_at, updated_at)
        VALUES(?, ?, ?, 'sending', 0, 0, 0, ?, ?)
        """,
        (
            int(message.from_user.id),
            text,
            json.dumps(buttons, ensure_ascii=False) if buttons else None,
            ts,
            ts,
        ),
    )

    control = BroadcastControl(pause_event=asyncio.Event())
    control.pause_event.set()
    broadcast_controls[broadcast_id] = control

    progress_msg = await message.answer(
        format_broadcast_info(
            {
                "total": 0,
                "sent": 0,
                "failed": 0,
                "status": "sending",
                "created_at": ts,
            }
        ),
        reply_markup=kb_broadcast_progress(broadcast_id, paused=False),
    )
    await db_execute(
        "UPDATE broadcasts SET progress_chat_id=?, progress_message_id=? WHERE id=?",
        (int(progress_msg.chat.id), int(progress_msg.message_id), int(broadcast_id)),
    )

    broadcast_tasks[broadcast_id] = asyncio.create_task(run_broadcast(bot, broadcast_id))
    await message.answer("✅ Yuborish boshlandi.", reply_markup=kb_admin_main())


@router.callback_query(F.data.startswith("bc:"))
async def cb_broadcast(call: CallbackQuery, bot: Bot) -> None:
    if call.from_user:
        await touch_user(call.from_user)
    admin = await get_admin(call.from_user.id)
    if not await admin_has(admin, "can_broadcast"):
        await call.answer("Ruxsat yo'q", show_alert=True)
        return

    try:
        _, action, bid_s = call.data.split(":", 2)
        broadcast_id = int(bid_s)
    except Exception:  # noqa: BLE001
        await call.answer("Xato", show_alert=True)
        return

    if not await db_fetchone("SELECT 1 FROM broadcasts WHERE id=?", (broadcast_id,)):
        await call.answer("Topilmadi", show_alert=True)
        return

    if action == "refresh":
        await broadcast_update_progress(bot, broadcast_id)
        await call.answer("Yangilandi")
        return

    if action == "pause":
        await db_execute("UPDATE broadcasts SET status=?, updated_at=? WHERE id=?", ("paused", now_ts(), broadcast_id))
        control = broadcast_controls.get(broadcast_id)
        if control:
            control.pause_event.clear()
        await broadcast_update_progress(bot, broadcast_id)
        await call.answer("Pauza")
        return

    if action == "resume":
        await db_execute("UPDATE broadcasts SET status=?, updated_at=? WHERE id=?", ("sending", now_ts(), broadcast_id))
        control = broadcast_controls.get(broadcast_id)
        if control:
            control.pause_event.set()
        await broadcast_update_progress(bot, broadcast_id)
        await call.answer("Davom etdi")
        return

    if action == "delete":
        await db_execute("UPDATE broadcasts SET status=?, updated_at=? WHERE id=?", ("canceled", now_ts(), broadcast_id))
        control = broadcast_controls.get(broadcast_id)
        if control:
            control.canceled = True
            control.pause_event.set()
        task = broadcast_tasks.get(broadcast_id)
        if task and not task.done():
            task.cancel()
        await broadcast_update_progress(bot, broadcast_id)
        await call.answer("Bekor qilindi")
        return

    await call.answer("Noma'lum amal", show_alert=True)


# -----------------------------
# Movies
# -----------------------------


@router.message(StateFilter(None), F.text == BTN_MOV_UPLOAD)
async def movie_upload_begin(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_movies"):
        return
    await state.clear()
    await state.set_state(MovieUploadStates.waiting_file)
    await message.answer("📤 Kino faylini yuboring (video yoki document).", reply_markup=kb_back_only())


@router.message(MovieUploadStates.waiting_file)
async def movie_upload_file(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await message.answer(
            "🎬 <b>Kinolar bo'limi</b>\nQuyidagi amallardan birini tanlang 👇",
            reply_markup=kb_movies_menu(),
        )
        return

    file_id = None
    file_type = None
    if message.video:
        file_id = message.video.file_id
        file_type = "video"
    elif message.document:
        file_id = message.document.file_id
        file_type = "document"

    if not file_id:
        await message.answer("❗ Iltimos, video yoki document fayl yuboring.")
        return

    await state.update_data(file_id=file_id, file_type=file_type)
    await state.set_state(MovieUploadStates.waiting_code)
    await message.answer("🔑 Kino kodini kiriting:", reply_markup=kb_back_only())


@router.message(MovieUploadStates.waiting_code, F.text)
async def movie_upload_code(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await message.answer(
            "🎬 <b>Kinolar bo'limi</b>\nQuyidagi amallardan birini tanlang 👇",
            reply_markup=kb_movies_menu(),
        )
        return

    code = normalize_code(message.text)
    if not code:
        await message.answer("❗ Kod bo'sh bo'lmasin.")
        return

    if await get_movie_by_code(code):
        await message.answer("❗ Bu kod allaqachon mavjud. Boshqa kod kiriting.")
        return

    await state.update_data(code=code)
    await state.set_state(MovieUploadStates.waiting_title)
    await message.answer("📝 Kino nomini kiriting:", reply_markup=kb_back_only())


@router.message(MovieUploadStates.waiting_title, F.text)
async def movie_upload_title(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await message.answer(
            "🎬 <b>Kinolar bo'limi</b>\nQuyidagi amallardan birini tanlang 👇",
            reply_markup=kb_movies_menu(),
        )
        return

    title = message.text.strip()
    if not title:
        await message.answer("❗ Nomi bo'sh bo'lmasin.")
        return

    await state.update_data(title=title)
    await state.set_state(MovieUploadStates.waiting_premium)
    kb = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="✅ Premium"), KeyboardButton(text="❌ Oddiy")],
            [KeyboardButton(text=BTN_BACK)],
        ],
        resize_keyboard=True,
        selective=True,
    )
    await message.answer("🔒 Bu kino Premium bo'lsinmi?", reply_markup=kb)


@router.message(MovieUploadStates.waiting_premium, F.text)
async def movie_upload_premium(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await message.answer(
            "🎬 <b>Kinolar bo'limi</b>\nQuyidagi amallardan birini tanlang 👇",
            reply_markup=kb_movies_menu(),
        )
        return

    premium_only = 0
    if message.text == "✅ Premium":
        premium_only = 1
    elif message.text == "❌ Oddiy":
        premium_only = 0
    else:
        await message.answer("❗ Tugmalardan birini tanlang.")
        return

    data = await state.get_data()
    ts = now_ts()
    await db_execute(
        """
        INSERT INTO movies(code, title, file_id, file_type, premium_only, uploaded_by, created_at, updated_at)
        VALUES(?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            data["code"],
            data["title"],
            data["file_id"],
            data["file_type"],
            premium_only,
            int(message.from_user.id),
            ts,
            ts,
        ),
    )
    await state.clear()
    premium_txt = "Ha" if premium_only else "Yo'q"
    await message.answer(
        "✅ <b>Kino saqlandi!</b>\n\n"
        f"🎬 Nomi: <b>{esc(data['title'])}</b>\n"
        f"🔑 Kod: <code>{esc(data['code'])}</code>\n"
        f"🔒 Premium: <b>{premium_txt}</b>",
        reply_markup=kb_movies_menu(),
    )


@router.message(StateFilter(None), F.text == BTN_MOV_EDIT)
async def movie_edit_begin(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_movies"):
        return
    await state.clear()
    await state.set_state(MovieEditStates.waiting_code)
    await message.answer("📝 Tahrirlamoqchi bo'lgan kino kodini kiriting:", reply_markup=kb_back_only())


@router.message(MovieEditStates.waiting_code, F.text)
async def movie_edit_got_code(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await message.answer(
            "🎬 <b>Kinolar bo'limi</b>\nQuyidagi amallardan birini tanlang 👇",
            reply_markup=kb_movies_menu(),
        )
        return

    code = normalize_code(message.text)
    movie = await get_movie_by_code(code)
    if not movie:
        await message.answer("❗ Kino topilmadi. Kodni tekshiring.")
        return

    await state.update_data(edit_code=code)
    await state.set_state(MovieEditStates.choosing_action)
    premium_txt = "Ha" if int(movie["premium_only"]) else "Yo'q"
    await message.answer(
        "📝 <b>Kino tahrirlash</b>\n\n"
        f"🎬 Kino: <b>{esc(movie['title'])}</b>\n"
        f"🔑 Kod: <code>{esc(movie['code'])}</code>\n"
        f"🔒 Premium: <b>{premium_txt}</b>\n\n"
        "Quyidagilardan birini tanlang 👇",
        reply_markup=kb_movie_edit_actions(),
    )


@router.message(MovieEditStates.choosing_action, F.text == BTN_MOV_SET_TITLE)
async def movie_edit_title_prompt(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    await state.set_state(MovieEditStates.waiting_new_title)
    await message.answer("✏️ Yangi nomini yuboring:", reply_markup=kb_back_only())


@router.message(MovieEditStates.waiting_new_title, F.text)
async def movie_edit_set_title(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.set_state(MovieEditStates.choosing_action)
        await message.answer("Amalni tanlang:", reply_markup=kb_movie_edit_actions())
        return
    title = message.text.strip()
    if not title:
        await message.answer("❗ Nomi bo'sh bo'lmasin.")
        return
    code = (await state.get_data())["edit_code"]
    await db_execute("UPDATE movies SET title=?, updated_at=? WHERE code=?", (title, now_ts(), code))
    await state.set_state(MovieEditStates.choosing_action)
    await message.answer("✅ Nomi yangilandi.", reply_markup=kb_movie_edit_actions())


@router.message(MovieEditStates.choosing_action, F.text == BTN_MOV_REPLACE_FILE)
async def movie_edit_file_prompt(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    await state.set_state(MovieEditStates.waiting_new_file)
    await message.answer("🔁 Yangi faylni yuboring (video yoki document).", reply_markup=kb_back_only())


@router.message(MovieEditStates.waiting_new_file)
async def movie_edit_set_file(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.set_state(MovieEditStates.choosing_action)
        await message.answer("Amalni tanlang:", reply_markup=kb_movie_edit_actions())
        return

    file_id = None
    file_type = None
    if message.video:
        file_id = message.video.file_id
        file_type = "video"
    elif message.document:
        file_id = message.document.file_id
        file_type = "document"

    if not file_id:
        await message.answer("❗ Iltimos, video yoki document fayl yuboring.")
        return

    code = (await state.get_data())["edit_code"]
    await db_execute("UPDATE movies SET file_id=?, file_type=?, updated_at=? WHERE code=?", (file_id, file_type, now_ts(), code))
    await state.set_state(MovieEditStates.choosing_action)
    await message.answer("✅ Fayl yangilandi.", reply_markup=kb_movie_edit_actions())


@router.message(MovieEditStates.choosing_action, F.text == BTN_MOV_TOGGLE_PREMIUM)
async def movie_edit_toggle_premium(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    code = (await state.get_data())["edit_code"]
    movie = await get_movie_by_code(code)
    if not movie:
        await state.clear()
        await message.answer("❗ Kino topilmadi.", reply_markup=kb_movies_menu())
        return
    new_val = 0 if int(movie["premium_only"]) else 1
    await db_execute("UPDATE movies SET premium_only=?, updated_at=? WHERE code=?", (new_val, now_ts(), code))
    premium_txt = "Ha" if new_val else "Yo'q"
    await message.answer(f"✅ Premium holati: <b>{premium_txt}</b>")


@router.message(MovieEditStates.choosing_action, F.text == BTN_MOV_DEL_THIS)
async def movie_edit_delete_prompt(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    code = (await state.get_data())["edit_code"]
    movie = await get_movie_by_code(code)
    if not movie:
        await state.clear()
        await message.answer("❗ Kino topilmadi.", reply_markup=kb_movies_menu())
        return
    kb = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="✅ Ha"), KeyboardButton(text="❌ Yo'q")], [KeyboardButton(text=BTN_BACK)]],
        resize_keyboard=True,
        selective=True,
    )
    await state.update_data(del_code=code)
    await state.set_state(MovieDeleteStates.confirming)
    await message.answer(f"🗑 '{esc(movie['title'])}' kinoni o'chirishni tasdiqlaysizmi?", reply_markup=kb)


@router.message(MovieEditStates.choosing_action, F.text == BTN_BACK)
async def movie_edit_back(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    await state.clear()
    await message.answer(
        "🎬 <b>Kinolar bo'limi</b>\nQuyidagi amallardan birini tanlang 👇",
        reply_markup=kb_movies_menu(),
    )


@router.message(StateFilter(None), F.text == BTN_MOV_DELETE)
async def movie_delete_begin(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_movies"):
        return
    await state.clear()
    await state.set_state(MovieDeleteStates.waiting_code)
    await message.answer("🗑 O'chirmoqchi bo'lgan kino kodini kiriting:", reply_markup=kb_back_only())


@router.message(MovieDeleteStates.waiting_code, F.text)
async def movie_delete_got_code(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await message.answer(
            "🎬 <b>Kinolar bo'limi</b>\nQuyidagi amallardan birini tanlang 👇",
            reply_markup=kb_movies_menu(),
        )
        return
    code = normalize_code(message.text)
    movie = await get_movie_by_code(code)
    if not movie:
        await message.answer("❗ Kino topilmadi.")
        return
    kb = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="✅ Ha"), KeyboardButton(text="❌ Yo'q")], [KeyboardButton(text=BTN_BACK)]],
        resize_keyboard=True,
        selective=True,
    )
    await state.update_data(del_code=code)
    await state.set_state(MovieDeleteStates.confirming)
    await message.answer(f"🗑 '{esc(movie['title'])}' kinoni o'chirishni tasdiqlaysizmi?", reply_markup=kb)


@router.message(MovieDeleteStates.confirming, F.text)
async def movie_delete_confirm(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text in (BTN_BACK, "❌ Yo'q"):
        await state.clear()
        await message.answer("Bekor qilindi.", reply_markup=kb_movies_menu())
        return
    if message.text != "✅ Ha":
        await message.answer("❗ Tugmalardan birini tanlang.")
        return
    code = (await state.get_data()).get("del_code")
    if not code:
        await state.clear()
        await message.answer("❗ Kod topilmadi.", reply_markup=kb_movies_menu())
        return
    await db_execute("DELETE FROM movies WHERE code=?", (code,))
    await state.clear()
    await message.answer("✅ Kino o'chirildi.", reply_markup=kb_movies_menu())


# -----------------------------
# Channels
# -----------------------------


@router.message(StateFilter(None), F.text == BTN_CH_ADD)
async def channel_add_begin(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_channels"):
        return
    await state.clear()
    await state.set_state(ChannelStates.waiting_channel)
    await message.answer(
        "🔗 Kanal/guruh ID, @username, https://t.me/... link yuboring yoki kanal postini forward qiling.",
        reply_markup=kb_back_only(),
    )


async def _resolve_chat_id_from_text(bot: Bot, text: str) -> int | None:
    t = (text or "").strip()
    if not t:
        return None
    if t.startswith("-100") or (t.startswith("-") and t[1:].isdigit()) or t.isdigit():
        with suppress(ValueError):
            return int(t)
    if "t.me/" in t:
        username = t.split("t.me/", 1)[1].strip()
        username = username.split("/", 1)[0]
        if username:
            chat = await bot.get_chat(username)
            return int(chat.id)
    if t.startswith("@"):
        chat = await bot.get_chat(t)
        return int(chat.id)
    if re.fullmatch(r"[A-Za-z0-9_]{5,}", t):
        chat = await bot.get_chat(t)
        return int(chat.id)
    return None


@router.message(ChannelStates.waiting_channel)
async def channel_add_got(message: Message, state: FSMContext, bot: Bot) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await message.answer(
            "🔒 <b>Kanallar bo'limi</b>\nQuyidagilardan birini tanlang 👇",
            reply_markup=kb_channels_menu(),
        )
        return

    chat_id: int | None = None
    if message.forward_from_chat:
        chat_id = int(message.forward_from_chat.id)
    elif message.text:
        with suppress(Exception):
            chat_id = await _resolve_chat_id_from_text(bot, message.text)

    if not chat_id:
        await message.answer("❗ Kanal aniqlanmadi. Qayta urinib ko'ring yoki postni forward qiling.")
        return

    try:
        chat = await bot.get_chat(chat_id)
        title = chat.title or chat.full_name or str(chat_id)
        username = chat.username
    except Exception as e:  # noqa: BLE001
        await message.answer(f"❗ Kanalni olishda xato: {e}")
        return

    await state.update_data(chat_id=chat_id, title=title, username=username)
    await state.set_state(ChannelStates.waiting_invite)
    await message.answer(
        "🔗 Invite link yuboring (ixtiyoriy).\nAgar kanal public bo'lsa, o'tkazib yuborishingiz mumkin.",
        reply_markup=kb_skip_or_back(),
    )


@router.message(ChannelStates.waiting_invite, F.text)
async def channel_add_invite(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await message.answer(
            "🔒 <b>Kanallar bo'limi</b>\nQuyidagilardan birini tanlang 👇",
            reply_markup=kb_channels_menu(),
        )
        return

    invite_link = None
    if message.text and message.text != BTN_SKIP:
        invite_link = message.text.strip()
        if invite_link.startswith("t.me/"):
            invite_link = f"https://{invite_link}"
        if not (invite_link.startswith("http://") or invite_link.startswith("https://")):
            await message.answer("❗ Link noto'g'ri. https://... yoki t.me/... bo'lsin. Yoki o'tkazib yuboring.")
            return

    data = await state.get_data()
    chat_id = int(data["chat_id"])
    title = data.get("title")
    username = data.get("username")
    await db_execute(
        """
        INSERT INTO channels(chat_id, title, username, invite_link, is_required, is_active, added_by, added_at)
        VALUES(?, ?, ?, ?, 1, 1, ?, ?)
        ON CONFLICT(chat_id) DO UPDATE SET
            title=excluded.title,
            username=excluded.username,
            invite_link=COALESCE(excluded.invite_link, channels.invite_link),
            is_active=1
        """,
        (chat_id, title, username, invite_link, int(message.from_user.id), now_ts()),
    )
    await state.clear()
    await message.answer(f"✅ Kanal ulandi!\n\n📌 {esc(title)}\n🆔 <code>{chat_id}</code>", reply_markup=kb_channels_menu())


@router.message(StateFilter(None), F.text == BTN_CH_LIST)
async def channel_list(message: Message) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_channels"):
        return
    chans = await db_fetchall("SELECT * FROM channels WHERE is_active=1 ORDER BY id DESC")
    if not chans:
        await message.answer("⚠️ Hozircha kanallar yo'q.", reply_markup=kb_channels_menu())
        return
    lines = ["📋 Kanallar ro'yxati:\n"]
    rows: list[list[InlineKeyboardButton]] = []
    for ch in chans:
        title = ch.get("title") or ch.get("username") or str(ch["chat_id"])
        cid = int(ch["chat_id"])
        lines.append(f"• {esc(title)} — <code>{cid}</code>")
        rows.append([InlineKeyboardButton(text=f"🗑 {title}", callback_data=f"ch:del:{cid}")])
    await message.answer("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("ch:del:"))
async def cb_channel_delete(call: CallbackQuery) -> None:
    if call.from_user:
        await touch_user(call.from_user)
    admin = await get_admin(call.from_user.id)
    if not await admin_has(admin, "can_channels"):
        await call.answer("Ruxsat yo'q", show_alert=True)
        return
    try:
        cid = int(call.data.split(":")[-1])
    except ValueError:
        await call.answer("Xato", show_alert=True)
        return
    await db_execute("UPDATE channels SET is_active=0 WHERE chat_id=?", (cid,))
    await call.answer("✅ O'chirildi")
    with suppress(Exception):
        await call.message.edit_text("✅ Kanal o'chirildi.")


# -----------------------------
# Admins management
# -----------------------------


@router.message(StateFilter(None), F.text == BTN_ADM_ADD)
async def admin_add_begin(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_admins"):
        return
    await state.clear()
    await state.set_state(AdminStates.waiting_add_id)
    await message.answer("➕ Yangi admin ID raqamini yuboring:", reply_markup=kb_back_only())


@router.message(AdminStates.waiting_add_id, F.text)
async def admin_add_got_id(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await message.answer(
            "👮 <b>Adminlar bo'limi</b>\nQuyidagilardan birini tanlang 👇",
            reply_markup=kb_admins_menu(),
        )
        return
    with suppress(ValueError):
        new_id = int(message.text.strip())
        if new_id > 0:
            await db_execute(
                """
                INSERT INTO admins(user_id, added_at, added_by, is_owner, is_active,
                                   can_stats, can_broadcast, can_movies, can_channels, can_admins, can_settings, can_premium)
                VALUES(?, ?, ?, 0, 1, 1, 1, 1, 1, 1, 1, 1)
                ON CONFLICT(user_id) DO UPDATE SET is_active=1
                """,
                (new_id, now_ts(), int(message.from_user.id)),
            )
            await state.clear()
            await message.answer("✅ Admin qo'shildi!", reply_markup=kb_admins_menu())
            return
    await message.answer("❗ ID faqat raqam bo'lishi kerak.")


@router.message(StateFilter(None), F.text == BTN_ADM_LIST)
async def admin_list(message: Message) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_admins"):
        return
    admins = await db_fetchall("SELECT * FROM admins WHERE is_active=1 ORDER BY is_owner DESC, user_id ASC")
    if not admins:
        await message.answer("⚠️ Adminlar yo'q.", reply_markup=kb_admins_menu())
        return
    rows: list[list[InlineKeyboardButton]] = []
    text_lines = ["📋 Adminlar ro'yxati:\n💠 Adminning imkoniyatlarini boshqarish uchun uning ustiga bosing 👇\n"]
    for a in admins:
        uid = int(a["user_id"])
        owner_mark = "⭐ " if a.get("is_owner") else ""
        text_lines.append(f"• {owner_mark}<code>{uid}</code>")
        rows.append([InlineKeyboardButton(text=f"👮 {uid}", callback_data=f"adm:manage:{uid}")])
    rows.append([InlineKeyboardButton(text=BTN_BACK, callback_data="adm:back")])
    await message.answer("\n".join(text_lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.message(StateFilter(None), F.text == BTN_ADM_REMOVE)
async def admin_remove_menu(message: Message) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_admins"):
        return
    admins = await db_fetchall("SELECT * FROM admins WHERE is_active=1 ORDER BY is_owner DESC, user_id ASC")
    rows: list[list[InlineKeyboardButton]] = []
    text_lines = ["📋 Adminlar ro'yxati:\n💠 O'chirish kerak bo'lgan admin ID ustiga bosing 👇\n"]
    for a in admins:
        if a.get("is_owner"):
            continue
        uid = int(a["user_id"])
        text_lines.append(f"• <code>{uid}</code>")
        rows.append([InlineKeyboardButton(text=f"🗑 {uid}", callback_data=f"adm:del:{uid}")])
    rows.append([InlineKeyboardButton(text=BTN_BACK, callback_data="adm:back")])
    await message.answer("\n".join(text_lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


def _admin_perm_buttons(target: dict[str, Any]) -> list[list[InlineKeyboardButton]]:
    uid = int(target["user_id"])
    perms = [
        ("can_stats", "📊 Stat"),
        ("can_broadcast", "📨 Xabar"),
        ("can_movies", "🎬 Kino"),
        ("can_channels", "🔒 Kanal"),
        ("can_admins", "👮 Admin"),
        ("can_settings", "⚙️ Soz"),
        ("can_premium", "⭐ Premium"),
    ]
    rows: list[list[InlineKeyboardButton]] = []
    for key, label in perms:
        val = bool(target.get(key))
        rows.append([InlineKeyboardButton(text=f"{'✅' if val else '❌'} {label}", callback_data=f"adm:t:{uid}:{key}")])
    rows.append([InlineKeyboardButton(text="🗑 Adminni o'chirish", callback_data=f"adm:del:{uid}")])
    rows.append([InlineKeyboardButton(text=BTN_BACK, callback_data="adm:back")])
    return rows


@router.callback_query(F.data.startswith("adm:"))
async def cb_admin_manage(call: CallbackQuery) -> None:
    if call.from_user:
        await touch_user(call.from_user)
    admin = await get_admin(call.from_user.id)
    if not await admin_has(admin, "can_admins"):
        await call.answer("Ruxsat yo'q", show_alert=True)
        return

    if call.data == "adm:back":
        with suppress(Exception):
            await call.message.delete()
        await call.answer()
        return

    parts = call.data.split(":")
    if len(parts) < 3:
        await call.answer("Xato", show_alert=True)
        return

    action = parts[1]
    uid = int(parts[2])
    target = await db_fetchone("SELECT * FROM admins WHERE user_id=? AND is_active=1", (uid,))
    if not target:
        await call.answer("Topilmadi", show_alert=True)
        return

    if action == "manage":
        text = f"👮 Admin: <code>{uid}</code>\n\nImkoniyatlar:"
        rows = (
            [[InlineKeyboardButton(text=BTN_BACK, callback_data="adm:back")]]
            if target.get("is_owner")
            else _admin_perm_buttons(target)
        )
        with suppress(Exception):
            await call.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
        await call.answer()
        return

    if action == "t":
        if target.get("is_owner"):
            await call.answer("Mumkin emas", show_alert=True)
            return
        perm = parts[3] if len(parts) > 3 else ""
        allowed = {
            "can_stats",
            "can_broadcast",
            "can_movies",
            "can_channels",
            "can_admins",
            "can_settings",
            "can_premium",
        }
        if perm not in allowed:
            await call.answer("Xato", show_alert=True)
            return
        cur_val = bool(target.get(perm))
        await db_execute(f"UPDATE admins SET {perm}=? WHERE user_id=?", (0 if cur_val else 1, uid))
        target = await db_fetchone("SELECT * FROM admins WHERE user_id=? AND is_active=1", (uid,))
        with suppress(Exception):
            await call.message.edit_reply_markup(
                reply_markup=InlineKeyboardMarkup(inline_keyboard=_admin_perm_buttons(target))
            )
        await call.answer("✅ Yangilandi")
        return

    if action == "del":
        if target.get("is_owner"):
            await call.answer("Mumkin emas", show_alert=True)
            return
        await db_execute("UPDATE admins SET is_active=0 WHERE user_id=?", (uid,))
        await call.answer("✅ O'chirildi")
        with suppress(Exception):
            await call.message.edit_text("✅ Admin o'chirildi.")
        return

    await call.answer("Noma'lum", show_alert=True)


# -----------------------------
# Settings: share/payments/premium
# -----------------------------


@router.message(StateFilter(None), F.text.startswith("🔗 Ulashish"))
async def settings_toggle_share(message: Message) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_settings"):
        return
    admin_ctx[int(message.from_user.id)] = "submenu"
    cur = (await get_setting("share_links", "1")) == "1"
    await set_setting("share_links", "0" if cur else "1")
    share_links = not cur
    await message.answer(
        f"✅ Ulashish holati: {'Ruxsat etilgan' if share_links else 'Cheklangan'}",
        reply_markup=kb_settings(share_links),
    )


@router.message(StateFilter(None), F.text == BTN_PAYMENTS)
async def payments_menu(message: Message) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_settings"):
        return
    admin_ctx[int(message.from_user.id)] = "submenu"
    await message.answer(
        "💳 <b>To'lov tizimlari</b>\nQuyidagilardan birini tanlang 👇",
        reply_markup=kb_payments_menu(),
    )


@router.message(StateFilter(None), F.text == BTN_PAY_AUTO)
async def payments_auto_menu(message: Message) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_settings"):
        return
    admin_ctx[int(message.from_user.id)] = "submenu"
    api_key = await get_setting("auto_payment_api_key", "")
    enabled = (await get_setting("auto_payment_enabled", "0")) == "1"
    api_key_txt = "✅ Kiritilgan" if api_key else "❌ Kiritilmagan"
    enabled_txt = "✅ Yoqilgan" if enabled else "❌ O'chirilgan"
    text = (
        "⚡ <b>Avto to'lov sozlamalari</b>\n\n"
        f"🔑 API Kalit: <b>{api_key_txt}</b>\n"
        f"⚡ Avto to'lov holati: <b>{enabled_txt}</b>"
    )
    await message.answer(text, reply_markup=kb_auto_payment(enabled))


@router.message(StateFilter(None), F.text == BTN_PAY_APIKEY)
async def payments_auto_setkey_prompt(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_settings"):
        return
    await state.clear()
    await state.set_state(AutoPaymentStates.waiting_api_key)
    await message.answer("🔑 <b>API Key</b> yuboring 👇", reply_markup=kb_back_only())


@router.message(AutoPaymentStates.waiting_api_key, F.text)
async def payments_auto_setkey(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await payments_auto_menu(message)
        return
    key = message.text.strip()
    await set_setting("auto_payment_api_key", key)
    await state.clear()
    await message.answer("✅ API Key saqlandi!", reply_markup=kb_payments_menu())


@router.message(StateFilter(None), F.text.in_(["✅ Yoqish", "❌ O'chirish"]))
async def payments_auto_toggle(message: Message) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_settings"):
        return
    enabled = (await get_setting("auto_payment_enabled", "0")) == "1"
    await set_setting("auto_payment_enabled", "0" if enabled else "1")
    await payments_auto_menu(message)


@router.message(StateFilter(None), F.text == BTN_PAY_SIMPLE)
async def payments_simple_menu(message: Message) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_settings"):
        return
    admin_ctx[int(message.from_user.id)] = "submenu"
    pays = await db_fetchall("SELECT * FROM payments WHERE is_active=1 ORDER BY id DESC")
    if not pays:
        await message.answer("⚠️ To'lov tizimlari mavjud emas.", reply_markup=kb_simple_payment_empty())
        return
    lines = ["📝 Oddiy to'lov tizimlari:\n"]
    rows: list[list[InlineKeyboardButton]] = []
    for p in pays:
        lines.append(f"• {esc(p['name'])} — {esc(p['account'])} — {esc(p['owner_name'])}")
        rows.append([InlineKeyboardButton(text=f"🗑 {p['name']}", callback_data=f"pay:del:{p['id']}")])
    await message.answer("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await message.answer("Amalni tanlang:", reply_markup=kb_simple_payment_empty())


@router.message(StateFilter(None), F.text == BTN_PAY_ADD)
async def payments_add_begin(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_settings"):
        return
    await state.clear()
    await state.set_state(PaymentStates.waiting_name)
    await message.answer(
        "➕ <b>To'lov tizimi qo'shish</b>\n\n"
        "📝 To'lov tizimi nomini kiriting:\n"
        "<i>Masalan: Click, Payme, Humo, Uzcard...</i>",
        reply_markup=kb_back_only(),
    )


@router.message(PaymentStates.waiting_name, F.text)
async def payments_add_name(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await payments_simple_menu(message)
        return
    name = message.text.strip()
    if not name:
        await message.answer("❗ Nom bo'sh bo'lmasin.")
        return
    await state.update_data(pay_name=name)
    await state.set_state(PaymentStates.waiting_account)
    await message.answer(
        "🔢 To'lov tizimi raqamini kiriting:\n"
        "<i>Masalan: karta yoki hisob raqami</i>",
        reply_markup=kb_back_only(),
    )


@router.message(PaymentStates.waiting_account, F.text)
async def payments_add_account(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await payments_simple_menu(message)
        return
    account = message.text.strip()
    if not account:
        await message.answer("❗ Raqam bo'sh bo'lmasin.")
        return
    await state.update_data(pay_account=account)
    await state.set_state(PaymentStates.waiting_owner)
    await message.answer(
        "👤 Hisob raqami egasining to'liq ismini kiriting:\n"
        "<i>Masalan: Ism Familiya</i>",
        reply_markup=kb_back_only(),
    )


@router.message(PaymentStates.waiting_owner, F.text)
async def payments_add_owner(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await payments_simple_menu(message)
        return
    owner = message.text.strip()
    if not owner:
        await message.answer("❗ Ism bo'sh bo'lmasin.")
        return
    data = await state.get_data()
    await db_execute(
        "INSERT INTO payments(name, account, owner_name, is_active, created_at) VALUES(?, ?, ?, 1, ?)",
        (data["pay_name"], data["pay_account"], owner, now_ts()),
    )
    await state.clear()
    await message.answer("✅ To'lov tizimi qo'shildi!", reply_markup=kb_payments_menu())


@router.callback_query(F.data.startswith("pay:del:"))
async def cb_pay_delete(call: CallbackQuery) -> None:
    if call.from_user:
        await touch_user(call.from_user)
    admin = await get_admin(call.from_user.id)
    if not await admin_has(admin, "can_settings"):
        await call.answer("Ruxsat yo'q", show_alert=True)
        return
    pid = int(call.data.split(":")[-1])
    await db_execute("UPDATE payments SET is_active=0 WHERE id=?", (pid,))
    await call.answer("✅ O'chirildi")
    with suppress(Exception):
        await call.message.edit_text("✅ To'lov tizimi o'chirildi.")


async def premium_tariffs_text_and_kb() -> tuple[str, InlineKeyboardMarkup | None]:
    tariffs = await db_fetchall("SELECT * FROM premium_tariffs ORDER BY id DESC")
    if not tariffs:
        return ("📋 Premium tariflar ro'yxati:\n\n⚠️ Hozircha tariflar mavjud emas.", None)
    lines = ["📋 Premium tariflar ro'yxati:\n"]
    rows: list[list[InlineKeyboardButton]] = []
    for t in tariffs:
        status = "✅" if t["is_active"] else "❌"
        lines.append(f"{status} {esc(t['name'])} — {t['duration_days']} kun — {t['price']} so'm")
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{'O‘chirish' if t['is_active'] else 'Faollashtirish'}: {t['name']}",
                    callback_data=f"tariff:toggle:{t['id']}",
                )
            ]
        )
    return ("\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))


@router.message(StateFilter(None), F.text == BTN_PREMIUM)
async def premium_menu(message: Message) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_premium"):
        return
    admin_ctx[int(message.from_user.id)] = "submenu"
    text, kb = await premium_tariffs_text_and_kb()
    if kb:
        await message.answer(text, reply_markup=kb)
    else:
        await message.answer(text)
    await message.answer("Premium bo'limi:", reply_markup=kb_premium_menu())


@router.message(StateFilter(None), F.text == BTN_TARIFF_ADD)
async def tariff_add_begin(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_premium"):
        return
    await state.clear()
    await state.set_state(TariffStates.waiting_name)
    await message.answer(
        "🚀 Yangi Premium tarif yaratish\nTarif nomini kiriting.\nNamuna: 1 oylik obuna / 3 oylik Premium / VIP tarif",
        reply_markup=kb_back_only(),
    )


@router.message(TariffStates.waiting_name, F.text)
async def tariff_add_name(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await premium_menu(message)
        return
    name = message.text.strip()
    if not name:
        await message.answer("❗ Nom bo'sh bo'lmasin.")
        return
    await state.update_data(t_name=name)
    await state.set_state(TariffStates.waiting_days)
    await message.answer(
        "📅 Tarif amal qilish muddatini kiriting\nNecha kun davomida amal qiladi?\nNamuna: 30 / 60 / 90",
        reply_markup=kb_back_only(),
    )


@router.message(TariffStates.waiting_days, F.text)
async def tariff_add_days(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await premium_menu(message)
        return
    with suppress(ValueError):
        days = int(message.text.strip())
        if 1 <= days <= 3650:
            await state.update_data(t_days=days)
            await state.set_state(TariffStates.waiting_price)
            await message.answer(
                "💰 Endi tarif narxini kiriting\nNarxni faqat raqamda kiriting.\nMasalan: 15000 / 50000",
                reply_markup=kb_back_only(),
            )
            return
    await message.answer("❗ Kun sonini faqat raqamda kiriting.")


@router.message(TariffStates.waiting_price, F.text)
async def tariff_add_price(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await premium_menu(message)
        return
    with suppress(ValueError):
        price = int(message.text.strip())
        if price > 0:
            data = await state.get_data()
            await db_execute(
                "INSERT INTO premium_tariffs(name, duration_days, price, is_active, created_at) VALUES(?, ?, ?, 0, ?)",
                (data["t_name"], int(data["t_days"]), price, now_ts()),
            )
            await state.clear()
            await message.answer(
                "✅ Premium tarif muvaffaqiyatli qo'shildi!\n"
                "Tarif tizimga qo'shildi va hozircha o'chiq holatda.\n"
                "Istasangiz, uni faollashtirishingiz mumkin.",
                reply_markup=kb_premium_menu(),
            )
            return
    await message.answer("❗ Narxni faqat raqamda kiriting.")


@router.callback_query(F.data.startswith("tariff:toggle:"))
async def cb_tariff_toggle(call: CallbackQuery) -> None:
    if call.from_user:
        await touch_user(call.from_user)
    admin = await get_admin(call.from_user.id)
    if not await admin_has(admin, "can_premium"):
        await call.answer("Ruxsat yo'q", show_alert=True)
        return
    tid = int(call.data.split(":")[-1])
    row = await db_fetchone("SELECT * FROM premium_tariffs WHERE id=?", (tid,))
    if not row:
        await call.answer("Topilmadi", show_alert=True)
        return
    await db_execute("UPDATE premium_tariffs SET is_active=? WHERE id=?", (0 if row["is_active"] else 1, tid))
    text, kb = await premium_tariffs_text_and_kb()
    with suppress(Exception):
        if kb:
            await call.message.edit_text(text, reply_markup=kb)
        else:
            await call.message.edit_text(text)
    await call.answer("✅ Yangilandi")


@router.message(StateFilter(None), F.text == BTN_PREMIUM_USER_MANAGE)
async def premium_user_manage_begin(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_premium"):
        return
    await state.clear()
    await state.set_state(PremiumUserStates.waiting_user_id)
    await message.answer(
        "🔍 Premium boshqarish uchun foydalanuvchi ID raqamini kiriting:",
        reply_markup=kb_back_only(),
    )


@router.message(PremiumUserStates.waiting_user_id, F.text)
async def premium_user_manage_got_id(message: Message, state: FSMContext) -> None:
    await touch_user(message.from_user)
    if message.text == BTN_BACK:
        await state.clear()
        await premium_menu(message)
        return
    with suppress(ValueError):
        uid = int(message.text.strip())
        if uid > 0:
            await state.clear()
            cur = await db_fetchone("SELECT * FROM premium_users WHERE user_id=?", (uid,))
            is_prem = bool(cur and cur.get("expires_at") and cur["expires_at"] > now_ts())
            exp = cur["expires_at"] if is_prem else None

            tariffs = await db_fetchall("SELECT * FROM premium_tariffs WHERE is_active=1 ORDER BY id DESC")
            rows: list[list[InlineKeyboardButton]] = []
            for t in tariffs:
                rows.append(
                    [
                        InlineKeyboardButton(
                            text=f"✅ {t['name']} ({t['duration_days']} kun)",
                            callback_data=f"puser:set:{uid}:{t['id']}",
                        )
                    ]
                )
            rows.append([InlineKeyboardButton(text="❌ Premiumni o'chirish", callback_data=f"puser:del:{uid}")])
            rows.append([InlineKeyboardButton(text=BTN_BACK, callback_data="puser:back")])

            status_txt = "✅ Ha" if is_prem else "❌ Yo'q"
            text = (
                "⭐ <b>Premium boshqarish</b>\n\n"
                f"👤 Foydalanuvchi: <code>{uid}</code>\n"
                f"⭐ Premium: <b>{status_txt}</b>\n"
            )
            if exp:
                text += f"⏳ Tugash vaqti: <b>{exp}</b>\n"
            text += "\nTarif tanlang (premium berish/uzaytirish):"
            await message.answer(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
            return
    await message.answer("❗ ID faqat raqam bo'lishi kerak.")


@router.callback_query(F.data.startswith("puser:"))
async def cb_premium_user(call: CallbackQuery) -> None:
    if call.from_user:
        await touch_user(call.from_user)
    admin = await get_admin(call.from_user.id)
    if not await admin_has(admin, "can_premium"):
        await call.answer("Ruxsat yo'q", show_alert=True)
        return

    if call.data == "puser:back":
        with suppress(Exception):
            await call.message.delete()
        await call.answer()
        return

    parts = call.data.split(":")
    action = parts[1]
    uid = int(parts[2])

    if action == "set":
        tid = int(parts[3])
        tariff = await db_fetchone("SELECT * FROM premium_tariffs WHERE id=? AND is_active=1", (tid,))
        if not tariff:
            await call.answer("Tarif topilmadi", show_alert=True)
            return
        days = int(tariff["duration_days"])
        cur = await db_fetchone("SELECT * FROM premium_users WHERE user_id=?", (uid,))
        base = datetime.now()
        if cur and cur.get("expires_at") and cur["expires_at"] > now_ts():
            with suppress(Exception):
                base = datetime.strptime(cur["expires_at"], "%Y-%m-%d %H:%M:%S")
        new_exp = (base + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        await db_execute(
            """
            INSERT INTO premium_users(user_id, tariff_id, expires_at, added_at, added_by)
            VALUES(?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                tariff_id=excluded.tariff_id,
                expires_at=excluded.expires_at,
                added_at=excluded.added_at,
                added_by=excluded.added_by
            """,
            (uid, tid, new_exp, now_ts(), int(call.from_user.id)),
        )
        await call.answer("✅ Premium berildi/uzaytirildi")
        with suppress(Exception):
            await call.message.edit_text(f"✅ Tayyor!\n\n👤 <code>{uid}</code>\n⏳ Tugash vaqti: <b>{new_exp}</b>")
        return

    if action == "del":
        await db_execute("DELETE FROM premium_users WHERE user_id=?", (uid,))
        await call.answer("✅ O'chirildi")
        with suppress(Exception):
            await call.message.edit_text(f"✅ Premium o'chirildi.\n\n👤 <code>{uid}</code>")
        return

    await call.answer("Noma'lum", show_alert=True)


@router.message(StateFilter(None), F.text == BTN_MOVIES)
async def admin_movies_menu(message: Message) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_movies"):
        return
    admin_ctx[int(message.from_user.id)] = "submenu"
    await message.answer(
        "🎬 <b>Kinolar bo'limi</b>\nQuyidagi amallardan birini tanlang 👇",
        reply_markup=kb_movies_menu(),
    )


@router.message(StateFilter(None), F.text == BTN_CHANNELS)
async def admin_channels_menu(message: Message) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_channels"):
        return
    admin_ctx[int(message.from_user.id)] = "submenu"
    text = (
        "🔒 <b>Kanallar bo'limi</b>\n"
        "Shaxsiy / so'rovli havola — ulash\n\n"
        "Quyida kanal/guruhni ulashning 3 ta oddiy usuli:\n"
        "1) <b>ID orqali</b> — kanal/guruh ID raqamini yuboring (odatda <code>-100...</code>).\n"
        "2) <b>Havola orqali</b> — @username yoki https://t.me/... yuboring.\n"
        "3) <b>Postni ulash</b> — kanaldan postni forward qiling (bot avtomatik taniydi).\n\n"
        "⬇️ Pastdan amalni tanlang."
    )
    await message.answer(text, reply_markup=kb_channels_menu())


@router.message(StateFilter(None), F.text == BTN_ADMINS)
async def admin_admins_menu(message: Message) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_admins"):
        return
    admin_ctx[int(message.from_user.id)] = "submenu"
    await message.answer(
        "👮 <b>Adminlar bo'limi</b>\n\n"
        "Bu yerda yangi admin qo'shishingiz yoki mavjudlarini boshqarishingiz mumkin 👇",
        reply_markup=kb_admins_menu(),
    )


@router.message(StateFilter(None), F.text == BTN_SETTINGS)
async def admin_settings_menu(message: Message) -> None:
    await touch_user(message.from_user)
    admin = await get_admin(message.from_user.id)
    if not await admin_has(admin, "can_settings"):
        return
    admin_ctx[int(message.from_user.id)] = "submenu"
    share_links = (await get_setting("share_links", "1")) == "1"
    await message.answer(
        "⚙️ <b>Sozlamalar</b>\nQuyidagilardan birini tanlang 👇",
        reply_markup=kb_settings(share_links),
    )


@router.message(Command("premium"))
async def cmd_premium(message: Message) -> None:
    await touch_user(message.from_user)
    tariffs = await db_fetchall("SELECT * FROM premium_tariffs WHERE is_active=1 ORDER BY id DESC")
    payments = await db_fetchall("SELECT * FROM payments WHERE is_active=1 ORDER BY id DESC")

    lines = ["⭐ Premium ma'lumotlari\n"]
    if tariffs:
        lines.append("📋 Tariflar:")
        for t in tariffs:
            lines.append(f"• {esc(t['name'])} — {t['duration_days']} kun — {t['price']} so'm")
    else:
        lines.append("⚠️ Hozircha aktiv tariflar yo'q.")

    lines.append("")
    if payments:
        lines.append("💳 To'lov tizimlari:")
        for p in payments:
            lines.append(f"• {esc(p['name'])}: {esc(p['account'])} ({esc(p['owner_name'])})")
    else:
        lines.append("⚠️ To'lov tizimlari mavjud emas.")

    await message.answer("\n".join(lines))


async def handle_movie_code(bot: Bot, message: Message, code: str) -> None:
    code = normalize_code(code)
    if not code:
        await message.answer("🎬 <b>Kino kodini yuboring</b> 👇")
        return

    admin = await get_admin(message.from_user.id)

    # Admin bypass subscribe gate
    if not admin:
        if not await ensure_access_or_ask_subscribe(bot, message):
            return

    movie = await get_movie_by_code(code)
    if not movie:
        await message.answer("❌ <b>Kino topilmadi</b>\n\n🔎 Kodni tekshiring va qayta yuboring.")
        return

    # Premium check (adminlarga cheklov qo'llanmaydi)
    if int(movie.get("premium_only") or 0) == 1 and not admin and not await user_is_premium(message.from_user.id):
        await message.answer(
            "🔒 <b>Bu kino Premium</b>\n\n"
            "⭐ Premium olish uchun /premium buyrug'ini bosing va tariflarni ko'ring.\n"
            "💳 To'lov tizimlarini ham shu yerda ko'rasiz.\n\n"
            "✅ To'lov qilgan bo'lsangiz, admin bilan bog'laning."
        )
        return

    caption = f"🎬 <b>{esc(movie['title'])}</b>\n🔑 Kod: <code>{esc(movie['code'])}</code>"
    try:
        if movie["file_type"] == "video":
            await bot.send_video(message.chat.id, movie["file_id"], caption=caption)
        else:
            await bot.send_document(message.chat.id, movie["file_id"], caption=caption)
        await log_download(message.from_user.id, code)
    except TelegramForbiddenError:
        await set_user_blocked(message.from_user.id, True)
    except TelegramBadRequest as e:
        await message.answer(f"❗ Fayl yuborishda xato: <code>{esc(e)}</code>")


@router.message(StateFilter(None), F.text)
async def user_text_handler(message: Message, bot: Bot) -> None:
    await touch_user(message.from_user)
    text = (message.text or "").strip()
    if not text or text.startswith("/"):
        return
    if await get_admin(message.from_user.id):
        if text.startswith("🔗 Ulashish"):
            return
        if text in {
            BTN_STATS,
            BTN_BROADCAST,
            BTN_MOVIES,
            BTN_CHANNELS,
            BTN_ADMINS,
            BTN_SETTINGS,
            BTN_BACK,
            BTN_MANAGE,
            # Broadcast
            BTN_BC_ADD_BUTTONS,
            BTN_BC_START,
            BTN_BC_CANCEL,
            BTN_SKIP,
            # Movies
            BTN_MOV_UPLOAD,
            BTN_MOV_EDIT,
            BTN_MOV_DELETE,
            BTN_MOV_SET_TITLE,
            BTN_MOV_REPLACE_FILE,
            BTN_MOV_TOGGLE_PREMIUM,
            BTN_MOV_DEL_THIS,
            # Channels
            BTN_CH_ADD,
            BTN_CH_LIST,
            # Admins
            BTN_ADM_ADD,
            BTN_ADM_REMOVE,
            BTN_ADM_LIST,
            # Settings / Payments / Premium
            BTN_PAYMENTS,
            BTN_PAY_AUTO,
            BTN_PAY_SIMPLE,
            BTN_PAY_ADD,
            BTN_PAY_APIKEY,
            "✅ Yoqish",
            "❌ O'chirish",
            BTN_PREMIUM,
            BTN_TARIFF_ADD,
            BTN_PREMIUM_USER_MANAGE,
        }:
            return
    await handle_movie_code(bot, message, text)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")

    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("BOT_TOKEN env o'rnatilmagan. Masalan: $env:BOT_TOKEN='123:ABC...'")

    owner_id_raw = os.getenv("OWNER_ID", "").strip()
    owner_id = int(owner_id_raw) if owner_id_raw.isdigit() else 0
    extra_admins = parse_id_list(os.getenv("ADMIN_IDS"))
    if owner_id <= 0 and extra_admins:
        owner_id = extra_admins[0]
    if owner_id <= 0:
        raise SystemExit("OWNER_ID env o'rnatilmagan. Masalan: $env:OWNER_ID='8269949671'")

    await db_init(owner_id, extra_admins)

    if DefaultBotProperties:
        bot = Bot(token=token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))  # type: ignore[arg-type]
    else:
        bot = Bot(token=token, parse_mode=ParseMode.HTML)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
