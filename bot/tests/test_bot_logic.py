"""Логика бота: рендер эмодзи, выдача и продление подписок, напоминания."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import texts
from app.config import Config, PlanView
from app.services import subscriptions as subs
from shared.db.base import Base
from shared.db.models import BotUser, EmojiMode, ExpiryNotification, Purchase

REMOTE_USER = {
    "id": 1,
    "username": "tg_777",
    "status": "ACTIVE",
    "trafficLimitBytes": 0,
    "trafficLimitStrategy": "NO_RESET",
    "subscriptionUrl": "https://sub.example/xyz",
    "activeInternalSquads": [],
}


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        yield s
    await engine.dispose()


@pytest.fixture
def config(monkeypatch):
    """Config с поддельной Remnawave: ответы в формате её API."""
    calls: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.content) if request.content else {}
        calls.append((f"{request.method} {request.url.path}", body))
        expire = body.get("expireAt")
        return httpx.Response(
            200, json={"response": {**REMOTE_USER, "expireAt": expire}}
        )

    from shared.remnawave import client as rw

    original = rw.RemnawaveClient.__init__

    def patched(self, base_url, token, **kwargs):
        original(self, base_url, token, **kwargs)
        self._client = httpx.AsyncClient(
            base_url=base_url, transport=httpx.MockTransport(handler)
        )

    monkeypatch.setattr(rw.RemnawaveClient, "__init__", patched)

    cfg = Config(
        token="1:x",
        enabled=True,
        emoji_mode=EmojiMode.PLAIN,
        premium_emoji={},
        brand="Test VPN",
        welcome_text=None,
        support_url=None,
        channel_url=None,
        channel_id=None,
        require_channel_sub=False,
        trial_enabled=True,
        trial_days=3,
        trial_squad_uuids=["squad-trial"],
        trial_hwid_limit=2,
        trial_traffic_gb=0,
        plans=[
            PlanView(
                id=1,
                title="Месяц",
                days=30,
                price_kopeks=19900,
                squad_uuids=["squad-main"],
                hwid_limit=5,
                traffic_limit_bytes=0,
            )
        ],
        remnawave_url="https://rw.example",
        remnawave_token="t",
    )
    # Config — frozen-датакласс, поэтому список вызовов отдаём рядом.
    return cfg, calls


# ── Эмодзи ────────────────────────────────────────────────────────────
def test_plain_mode_uses_unicode() -> None:
    out = texts.render("{@shield} Привет", EmojiMode.PLAIN)
    assert out == "🛡 Привет"


def test_premium_mode_wraps_configured_ids() -> None:
    out = texts.render(
        "{@shield} Привет", EmojiMode.PREMIUM, {"shield": "5237699328843200968"}
    )
    assert out == '<tg-emoji emoji-id="5237699328843200968">🛡</tg-emoji> Привет'


def test_premium_mode_uses_builtin_ids_without_map() -> None:
    """Карта из панели пуста — берём встроенные id набора, а не рисуем
    обычные символы: премиум-оформление работает «из коробки»."""
    from app.icons import ICONS

    entry = ICONS["shield"]
    out = texts.render("{@shield} Привет", EmojiMode.PREMIUM, {})
    assert out == f'<tg-emoji emoji-id="{entry.emoji_id}">{entry.placeholder}</tg-emoji> Привет'


def test_premium_placeholder_matches_the_sticker_set() -> None:
    """Заглушка внутри тега обязана совпадать с эмодзи набора, иначе
    Telegram отвергает всё сообщение целиком (ENTITY_TEXT_INVALID)."""
    from app.icons import ICONS

    for name, entry in ICONS.items():
        if entry.emoji_id:
            assert entry.premium_char, f"у иконки {name} нет заглушки набора"
            assert entry.placeholder == entry.premium_char


def test_panel_override_wins_over_builtin() -> None:
    """Свой id из панели важнее встроенного; заглушкой к нему идёт обычный
    символ — эмодзи чужого набора нам неизвестно."""
    from app.icons import ICONS

    out = texts.render("{@shield}{@clock}", EmojiMode.PREMIUM, {"shield": "1"})
    clock = ICONS["clock"]
    assert out.startswith('<tg-emoji emoji-id="1">' + ICONS["shield"].plain + "</tg-emoji>")
    assert out.endswith(f'<tg-emoji emoji-id="{clock.emoji_id}">{clock.placeholder}</tg-emoji>')


def test_render_substitutes_values() -> None:
    out = texts.render("{@check} до {until}", EmojiMode.PLAIN, until="01.01.2027")
    assert out == "✅ до 01.01.2027"


# ── Приветствие меню ──────────────────────────────────────────────────
def test_menu_text_custom_welcome_substitutes_name_and_brand(config) -> None:
    from app.handlers import _menu_text

    cfg, _ = config
    cfg = replace(cfg, welcome_text="{@shield} {brand}: привет, {name}!")
    user = BotUser(telegram_id=1)

    out = _menu_text(cfg, name="Иван", user=user)

    assert out == "🛡 Test VPN: привет, Иван!"


def test_menu_text_escapes_name(config) -> None:
    from app.handlers import _menu_text

    cfg, _ = config
    cfg = replace(cfg, welcome_text="Привет, {name}!")
    user = BotUser(telegram_id=1)

    out = _menu_text(cfg, name="<b>Иван & Ко</b>", user=user)

    assert out == "Привет, &lt;b&gt;Иван &amp; Ко&lt;/b&gt;!"


def test_menu_text_does_not_expand_braces_inside_name(config) -> None:
    """Имя вставляется после замены {brand}, поэтому фигурные скобки в нём
    не должны раскрываться повторно."""
    from app.handlers import _menu_text

    cfg, _ = config
    cfg = replace(cfg, welcome_text="{brand}: {name}")
    user = BotUser(telegram_id=1)

    out = _menu_text(cfg, name="{brand}", user=user)

    assert out == "Test VPN: {brand}"


def test_menu_text_custom_welcome_without_name_is_unchanged(config) -> None:
    from app.handlers import _menu_text

    cfg, _ = config
    cfg = replace(cfg, welcome_text="Добро пожаловать в {brand}")
    user = BotUser(telegram_id=1)

    out = _menu_text(cfg, name="Иван", user=user)

    assert out == "Добро пожаловать в Test VPN"


def test_menu_text_default_when_welcome_empty(config) -> None:
    from app.handlers import _menu_text

    cfg, _ = config
    user = BotUser(telegram_id=1)

    out = _menu_text(cfg, name="Иван", user=user)

    assert "👤 Иван" in out
    assert "Подписки нет" in out
    assert "Выберите действие:" in out


def test_menu_text_status_active_with_date(config) -> None:
    from app.handlers import _menu_text

    cfg, _ = config
    user = BotUser(
        telegram_id=1,
        remnawave_uuid="u",
        expire_at=datetime(2027, 11, 30, tzinfo=UTC),
    )

    out = _menu_text(cfg, name="Иван", user=user)

    assert "Подписка активна до 30.11.2027" in out


def test_menu_text_status_expired_without_date(config) -> None:
    from app.handlers import _menu_text

    cfg, _ = config
    user = BotUser(
        telegram_id=1,
        remnawave_uuid="u",
        expire_at=datetime(2026, 1, 1, tzinfo=UTC),
    )

    out = _menu_text(cfg, name="Иван", user=user)

    assert "Подписка закончилась" in out
    assert "01.01.2026" not in out


def test_menu_text_status_perpetual_without_date(config) -> None:
    from app.handlers import _menu_text

    cfg, _ = config
    user = BotUser(telegram_id=1, remnawave_uuid="u")

    out = _menu_text(cfg, name="Иван", user=user)

    assert "Подписка активна" in out
    assert "Подписка активна до" not in out


def test_menu_text_custom_welcome_substitutes_subscription_status(config) -> None:
    from app.handlers import _menu_text

    cfg, _ = config
    cfg = replace(cfg, welcome_text="Статус: {subscription}")
    user = BotUser(
        telegram_id=1,
        remnawave_uuid="u",
        expire_at=datetime(2027, 11, 30, tzinfo=UTC),
    )

    out = _menu_text(cfg, name="Иван", user=user)

    assert out == "Статус: Подписка активна до 30.11.2027"


def test_min_plan_price_is_base_without_campaign(config) -> None:
    cfg, _ = config
    assert cfg.min_plan_price() == 19900


def test_min_plan_price_uses_campaign_discount(config) -> None:
    from app.config import discounted_kopeks

    cfg, _ = config
    cfg = replace(cfg, discount_percent=50)
    assert cfg.min_plan_price() == discounted_kopeks(19900, 50)


def test_min_plan_price_without_plans(config) -> None:
    cfg, _ = config
    assert replace(cfg, plans=[]).min_plan_price() == 0


def test_low_balance_header_and_default() -> None:
    from app.workers.low_balance import LOW_BALANCE_HEADER
    from shared import botcopy

    assert LOW_BALANCE_HEADER == (
        "<b>СРЕДСТВ НА БАЛАНСЕ ДЛЯ АВТОПРОДЛЕНИЯ НЕДОСТАТОЧНО</b>"
    )
    text = botcopy.default_message("low_balance")
    assert LOW_BALANCE_HEADER in text
    assert "Пополните баланс" in text


async def test_low_balance_send_on_enable_is_short(config) -> None:
    from app.workers.low_balance import send_on_enable

    class FakeBot:
        def __init__(self):
            self.sent = []

        async def send_message(self, chat_id, text, **kw):
            self.sent.append((chat_id, text))

    cfg, _ = config
    bot = FakeBot()
    user = BotUser(telegram_id=1)
    ok = await send_on_enable(bot, cfg, user, 0, 19900)
    assert ok
    _, text = bot.sent[0]
    assert "Пополните баланс" in text
    assert "0 ₽" in text
    assert "199 ₽" in text


def test_purchase_history_admin_days_labels() -> None:
    from app.handlers import _purchase_line

    day = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
    added = Purchase(
        user_id=1, days=1, source="admin_days", amount_kopeks=0, created_at=day
    )
    removed = Purchase(
        user_id=1, days=-1, source="admin_days_remove", amount_kopeks=0, created_at=day
    )
    assert _purchase_line(added, {}) == "• 06.12.2026 · Начислено администрацией"
    assert _purchase_line(removed, {}) == "• 06.12.2026 · Отозвано администрацией"


def test_purchase_history_negative_days_have_minus_not_plus_minus() -> None:
    from app.handlers import _purchase_line

    day = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
    removed = Purchase(
        user_id=1, days=-3, source="manual", amount_kopeks=0, created_at=day
    )
    line = _purchase_line(removed, {})
    assert "−3 дня" in line
    assert "+-3" not in line


# ── Пользователи ──────────────────────────────────────────────────────
async def test_get_or_create_is_idempotent(db) -> None:
    first = await subs.get_or_create_user(db, 777, username="ivan")
    await db.commit()
    second = await subs.get_or_create_user(db, 777, username="ivan_new")

    assert first.id == second.id
    # Профиль обновляется при каждом обращении.
    assert second.username == "ivan_new"


async def test_returning_user_unmarked_as_blocked(db) -> None:
    user = await subs.get_or_create_user(db, 777)
    user.has_stopped_bot = True
    await db.commit()

    again = await subs.get_or_create_user(db, 777)
    assert again.has_stopped_bot is False


# ── Выдача доступа ────────────────────────────────────────────────────
async def test_trial_creates_remote_user_and_marks_used(db, config) -> None:
    config, calls = config
    user = await subs.get_or_create_user(db, 777)
    user = await subs.grant_trial(db, config, user)
    await db.commit()

    assert user.trial_used is True
    assert user.remnawave_uuid == "1"
    assert user.subscription_url == "https://sub.example/xyz"
    assert subs.is_active(user)

    method, body = calls[0]
    assert method == "POST /api/users"
    # Сквады и лимит устройств берутся из настроек, а не захардкожены.
    assert body["activeInternalSquads"] == ["squad-trial"]
    assert body["hwidDeviceLimit"] == 2
    assert body["telegramId"] == 777


async def test_purchase_extends_existing_subscription(db, config) -> None:
    """Продление считается от даты окончания, а не от «сегодня»."""
    config, calls = config
    user = await subs.get_or_create_user(db, 777)
    user.remnawave_uuid = "1"
    user.expire_at = datetime.now(UTC) + timedelta(days=10)
    await db.flush()

    await subs.grant_plan(db, config, user, config.plans[0], source="manual")

    method, body = calls[-1]
    # Существующий пользователь обновляется, а не создаётся заново —
    # ссылка подписки у клиента остаётся прежней.
    assert method == "PATCH /api/users"
    expire = datetime.fromisoformat(body["expireAt"])
    assert 39 <= (expire - datetime.now(UTC)).days <= 40


async def test_expired_subscription_restarts_from_now(db, config) -> None:
    config, calls = config
    user = await subs.get_or_create_user(db, 777)
    user.remnawave_uuid = "1"
    user.expire_at = datetime.now(UTC) - timedelta(days=100)
    await db.flush()

    await subs.grant_plan(db, config, user, config.plans[0], source="manual")

    _, body = calls[-1]
    expire = datetime.fromisoformat(body["expireAt"])
    assert 29 <= (expire - datetime.now(UTC)).days <= 30


async def test_purchase_is_recorded(db, config) -> None:
    config, _ = config
    user = await subs.get_or_create_user(db, 777)
    await subs.grant_plan(db, config, user, config.plans[0], source="payment")
    await db.commit()

    purchase = await db.get(Purchase, 1)
    assert purchase.days == 30
    assert purchase.amount_kopeks == 19900
    assert purchase.source == "payment"


def test_is_active_handles_naive_datetimes() -> None:
    """SQLite отдаёт даты без зоны — сравнение не должно падать."""
    user = BotUser(telegram_id=1)
    user.expire_at = (datetime.now(UTC) + timedelta(days=1)).replace(tzinfo=None)
    assert subs.is_active(user) is True

    user.expire_at = (datetime.now(UTC) - timedelta(days=1)).replace(tzinfo=None)
    assert subs.is_active(user) is False

    user.expire_at = None
    assert subs.is_active(user) is False


# ── Напоминания ───────────────────────────────────────────────────────
def test_expiry_windows() -> None:
    from app.workers.expiry import _window_for

    now = datetime.now(UTC)
    assert _window_for(now + timedelta(days=10), now) is None
    assert _window_for(now + timedelta(days=2), now) == "3d"
    assert _window_for(now + timedelta(hours=12), now) == "1d"
    assert _window_for(now - timedelta(days=1), now) == "expired"


async def test_expiry_notification_is_unique(db) -> None:
    """Повторная отметка того же окна не проходит — дублей не будет."""
    from sqlalchemy.exc import IntegrityError

    user = await subs.get_or_create_user(db, 777)
    await db.flush()
    expire = datetime.now(UTC) + timedelta(days=1)

    db.add(
        ExpiryNotification(
            user_id=user.id, window="1d", expire_at=expire, sent_at=datetime.now(UTC)
        )
    )
    await db.flush()

    db.add(
        ExpiryNotification(
            user_id=user.id, window="1d", expire_at=expire, sent_at=datetime.now(UTC)
        )
    )
    with pytest.raises(IntegrityError):
        await db.flush()


# ── Картинки экранов ───────────────────────────────────────────────────
async def test_screen_photo_subscription_none_fallback(
    db, config, tmp_path, monkeypatch
) -> None:
    """Клиент без активной подписки на неглавных экранах видит фото
    «Подписки нет» (если оно загружено). Главное меню, экраны со своим
    фото и клиенты с подпиской — как раньше."""
    from app import config as config_module
    from app.handlers import _screen_photo

    cfg, _ = config
    monkeypatch.setattr(config_module, "MENU_PHOTO_DIR", str(tmp_path))
    (tmp_path / "menu.png").write_bytes(b"x")
    (tmp_path / "none.png").write_bytes(b"y")
    (tmp_path / "plans.png").write_bytes(b"z")
    cfg = replace(
        cfg,
        menu_photo="menu.png",
        message_photos={
            **cfg.message_photos,
            "subscription_none": "none.png",
            "plans_header": "plans.png",
        },
    )

    test_session = async_sessionmaker(db.bind, expire_on_commit=False)
    monkeypatch.setattr("app.handlers.session", test_session)

    async with test_session() as s:
        s.add(
            BotUser(
                telegram_id=1,
                remnawave_uuid="u",
                expire_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
        s.add(BotUser(telegram_id=2))
        await s.commit()

    menu_path = str(tmp_path / "menu.png")
    none_path = str(tmp_path / "none.png")
    plans_path = str(tmp_path / "plans.png")

    # Активная подписка — обычная картинка меню.
    assert await _screen_photo(cfg, 1, None, menu=True) == menu_path
    # Нет подписки — фото «Подписки нет».
    assert await _screen_photo(cfg, 2, None, menu=True) == none_path
    # Главное меню — всегда картинка меню.
    assert await _screen_photo(cfg, 2, None, menu=False) == menu_path
    # Свой ключ сообщения — приоритетнее правила про «Подписки нет».
    assert await _screen_photo(cfg, 2, "plans_header", menu=True) == plans_path
    # Неизвестный пользователь — картинка меню.
    assert await _screen_photo(cfg, 999, None, menu=True) == menu_path
    # Своего фото у «Подписки нет» нет — поведение как раньше.
    cfg_without_none = replace(
        cfg,
        message_photos={
            k: v for k, v in cfg.message_photos.items() if k != "subscription_none"
        },
    )
    assert await _screen_photo(cfg_without_none, 2, None, menu=True) == menu_path
