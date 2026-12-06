"""Проверки оформления клавиатур.

Telegram отвергает всё сообщение целиком, если у кнопки недопустимый
`style` или слишком длинный `callback_data`. Проверено на живом API:
допустимы ровно primary, success и danger. Поэтому здесь обходятся все
экраны разом — дешевле поймать это тестом, чем «сообщение не отправилось»
у клиента.
"""

from dataclasses import replace

from aiogram.types import InlineKeyboardMarkup

from app import connection, keyboards
from app.config import Config, PlanView
from app.icons import ALLOWED_STYLES
from shared.db.models import EmojiMode

PLANS = [
    PlanView(
        id=i,
        title=title,
        days=days,
        price_kopeks=price,
        squad_uuids=["s"],
        hwid_limit=3,
        traffic_limit_bytes=0,
        category_id=category_id,
        category_title=category_title,
    )
    for i, (title, days, price, category_id, category_title) in enumerate(
        [
            ("1 месяц", 30, 8500, 1, "Базовый"),
            ("1 год", 365, 84900, 1, "Базовый"),
            ("1 месяц", 30, 20300, 2, "VIP"),
        ],
        start=1,
    )
]

PACKAGES = [
    __import__("app.config", fromlist=["TrafficPackageView"]).TrafficPackageView(
        id=1, title="50 ГБ", traffic_gb=50, price_kopeks=9900
    ),
    __import__("app.config", fromlist=["TrafficPackageView"]).TrafficPackageView(
        id=2, title="200 ГБ", traffic_gb=200, price_kopeks=29900
    ),
]

CONFIG = Config(
    token="1:x",
    enabled=True,
    emoji_mode=EmojiMode.PLAIN,
    premium_emoji={},
    brand="LUX VPN",
    welcome_text=None,
    support_url="https://t.me/support",
    channel_url="https://t.me/channel",
    channel_id="@channel",
    require_channel_sub=True,
    trial_enabled=True,
    trial_days=3,
    trial_squad_uuids=["s"],
    trial_hwid_limit=3,
    trial_traffic_gb=0,
    referral_enabled=True,
    plans=PLANS,
    traffic_packages=PACKAGES,
    privacy_policy_url="https://example.com/p",
    terms_url="https://example.com/t",
    platega_enabled=True,
    platega_merchant_id="m",
    platega_secret="s",
    stars_enabled=True,
)


class _Sub:
    def __init__(self, id_: int, expire_at=None):
        self.id = id_
        self.expire_at = expire_at


def _all_markups() -> dict[str, InlineKeyboardMarkup]:
    url = "https://sub.example.com/abcdef"
    markups = {
        "main_menu": keyboards.main_menu(
            CONFIG, trial_available=True, has_subscription=True, can_connect=True
        ),
        "main_menu_new": keyboards.main_menu(
            CONFIG, trial_available=True, has_subscription=False, can_connect=False
        ),
        "back": keyboards.back_to_menu(CONFIG),
        "cancel": keyboards.cancel_to_menu(CONFIG),
        "channel_gate": keyboards.channel_gate(CONFIG),
        "categories": keyboards.categories_menu(CONFIG, discount_percent=25),
        "plans": keyboards.plans_menu(CONFIG, category_id=1, discount_percent=25),
        "plans_renew": keyboards.plans_menu(
            CONFIG, prefix="renewbuy-7", category_id=2, back="profile"
        ),
        "providers": keyboards.providers_menu(CONFIG, purpose="plan", target="1"),
        "providers_renew": keyboards.providers_menu(CONFIG, purpose="renew", target="7-1"),
        "pay": keyboards.pay_menu(CONFIG, pay_url="https://pay.example", payment_id=42),
        "traffic_packages": keyboards.traffic_packages_menu(CONFIG, 7),
        "providers_traffic": keyboards.providers_menu(
            CONFIG, purpose="traffic", target="7-1", back="subtraffic:7"
        ),
        "devices": keyboards.devices_menu(CONFIG, True, subscription_id=7),
        "devices_empty": keyboards.devices_menu(CONFIG, False, subscription_id=7),
        "profile": keyboards.profile_menu(CONFIG),
        "about": keyboards.about_menu(CONFIG),
        "providers_donation": keyboards.providers_menu(
            CONFIG, purpose="donation", target="100"
        ),
        "wallet": keyboards.wallet_menu(CONFIG),
        "referral": keyboards.referral_menu(CONFIG, "https://t.me/bot?start=ref_ABC"),
        "connect_devices": connection.devices_keyboard(7, url),
    }
    for device in connection.APPS:
        markups[f"connect_apps_{device}"] = connection.apps_keyboard(7, device)
        for app in ("incy", "happ"):
            markups[f"connect_{device}_{app}"] = connection.instruction_keyboard(7, device, app, url)
    return markups


def test_button_styles_are_supported_by_telegram() -> None:
    for name, markup in _all_markups().items():
        for row in markup.inline_keyboard:
            for button in row:
                style = getattr(button, "style", None)
                assert style is None or style in ALLOWED_STYLES, (name, button.text, style)


def test_callback_data_within_telegram_limit() -> None:
    """64 байта — жёсткий лимит Telegram на callback_data."""
    for name, markup in _all_markups().items():
        for row in markup.inline_keyboard:
            for button in row:
                if button.callback_data:
                    assert len(button.callback_data.encode()) <= 64, (name, button.callback_data)


def test_every_button_is_actionable_and_labelled() -> None:
    for name, markup in _all_markups().items():
        assert markup.inline_keyboard, name
        for row in markup.inline_keyboard:
            assert row, f"пустой ряд в {name}"
            for button in row:
                assert button.text.strip(), name
                assert (
                    button.callback_data or button.url or button.copy_text
                ), f"кнопка «{button.text}» в {name} ничего не делает"


def test_icon_ids_look_like_custom_emoji() -> None:
    for name, markup in _all_markups().items():
        for row in markup.inline_keyboard:
            for button in row:
                icon = getattr(button, "icon_custom_emoji_id", None)
                if icon is not None:
                    assert icon.isdigit(), (name, button.text, icon)


def test_instruction_text_covers_every_device_and_app() -> None:
    for device in connection.APPS:
        for app in ("incy", "happ"):
            text = connection.instruction_text(device, app)
            assert "https://" not in text
            assert connection.APPS[device]["title"] in text
            assert len(text) <= 4096, (device, app, len(text))


def _back_callback(markup) -> str:
    return next(b.callback_data for row in markup.inline_keyboard for b in row if b.text == "Назад")


def test_connect_devices_back_follows_origin() -> None:
    url = "https://sub.example/x"
    assert _back_callback(connection.devices_keyboard(7, url, origin="m")) == "menu"
    assert _back_callback(connection.devices_keyboard(7, url, origin="s")) == "profile"


def test_instruction_back_returns_to_apps() -> None:
    url = "https://sub.example/x"
    markup = connection.instruction_keyboard(7, "ios", "incy", url, origin="m")
    assert _back_callback(markup) == "conn:7:ios:m"
    labels = [b.text for row in markup.inline_keyboard for b in row]
    assert "QR-код для сканирования" in labels
    assert "К подписке" not in labels
    assert "Другое приложение" not in labels
    assert "Другое устройство" not in labels


def test_apps_back_returns_to_devices() -> None:
    markup = connection.apps_keyboard(7, "ios", origin="m")
    assert _back_callback(markup) == "connect:7:m"
    rows = [[b.text for b in row] for row in markup.inline_keyboard]
    assert rows[0] == ["Happ", "INCY"]


def test_devices_have_no_copy_or_qr_buttons() -> None:
    markup = connection.devices_keyboard(7, "https://sub.example/x", origin="m")
    labels = [b.text for row in markup.inline_keyboard for b in row]
    assert "QR-код для сканирования" not in labels
    assert "Скопировать ссылку подписки" not in labels


def test_connect_keyboards_carry_subscription_id() -> None:
    """Инструкция должна вести к тому же ключу, а не к «какому-нибудь»."""
    markup = connection.instruction_keyboard(42, "ios", "incy", "https://sub.example/x")
    targets = [b.callback_data for row in markup.inline_keyboard for b in row if b.callback_data]
    assert "conn:42:ios:m" in targets
    assert "qr:42:ios:incy:m" in targets


def test_notification_menu_markup() -> None:
    from app import ui

    button = ui.menu_markup().inline_keyboard[0][0]
    assert button.text == "Главное меню"
    assert button.callback_data == "menu"


def test_with_menu_adds_one_button_and_skips_duplicates() -> None:
    from aiogram.types import InlineKeyboardButton
    from app import ui

    base = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Действие", callback_data="x")]]
    )
    with_menu = ui.with_menu(base)
    assert with_menu.inline_keyboard[-1][0].callback_data == "menu"
    assert len(with_menu.inline_keyboard) == 2

    already = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Назад", callback_data="menu")]]
    )
    assert ui.with_menu(already) is already


async def test_send_to_chat_adds_menu_button() -> None:
    from app import ui

    class FakeBot:
        def __init__(self):
            self.calls = []

        async def send_message(self, chat_id, text, reply_markup=None, **kw):
            self.calls.append((chat_id, text, reply_markup))

    bot = FakeBot()
    await ui.send_to_chat(bot, 1, "уведомление")
    assert bot.calls[0][2] is not None
    assert bot.calls[0][2].inline_keyboard[0][0].callback_data == "menu"

    await ui.send_to_chat(bot, 1, "без меню", menu=False)
    assert bot.calls[1][2] is None


def test_main_menu_hides_connect_without_subscription() -> None:
    labels = [
        b.text
        for row in keyboards.main_menu(
            CONFIG, trial_available=False, has_subscription=False, can_connect=False
        ).inline_keyboard
        for b in row
    ]
    assert "Подключиться" not in labels
    assert "Поддержать проект" in labels and "О сервисе" in labels


def test_main_menu_hides_connect_for_expired_subscription() -> None:
    labels = [
        b.text
        for row in keyboards.main_menu(
            CONFIG, trial_available=False, has_subscription=True, can_connect=False
        ).inline_keyboard
        for b in row
    ]
    assert "Подключиться" not in labels
    assert "Продлить подписку" in labels


def test_main_menu_shows_connect_for_active_subscription() -> None:
    labels = [
        b.text
        for row in keyboards.main_menu(
            CONFIG, trial_available=False, has_subscription=True, can_connect=True
        ).inline_keyboard
        for b in row
    ]
    assert "Подключиться" in labels


def test_main_menu_has_no_subscription_button() -> None:
    markup = keyboards.main_menu(
        CONFIG, trial_available=False, has_subscription=True, can_connect=True
    )
    labels = [b.text for row in markup.inline_keyboard for b in row]
    callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "Подписка" not in labels
    assert "my_subscriptions" not in callbacks


def test_about_menu_holds_links_and_documents() -> None:
    labels = [b.text for row in keyboards.about_menu(CONFIG).inline_keyboard for b in row]
    assert "Наш канал" in labels
    assert "Поддержка" in labels
    assert "Политика конфиденциальности" in labels
    assert "Пользовательское соглашение" in labels
    assert "Назад" in labels


def test_profile_has_no_documents_anymore() -> None:
    labels = [b.text for row in keyboards.profile_menu(CONFIG).inline_keyboard for b in row]
    assert "Политика конфиденциальности" not in labels
    assert "Пользовательское соглашение" not in labels
    assert "Баланс: 0 ₽" in labels


def test_donation_providers_have_no_wallet() -> None:
    markup = keyboards.providers_menu(CONFIG, purpose="donation", target="100")
    callbacks = [b.callback_data for row in markup.inline_keyboard for b in row if b.callback_data]
    assert "pay:donation:platega:100" in callbacks
    assert "pay:donation:wallet:100" not in callbacks
    assert "pay:donation:free:100" not in callbacks


def test_donation_providers_have_no_rollypay() -> None:
    """Поддержка проекта — только Platega, cisPay, CryptoBot и Stars:
    резервный СБП (RollyPay) в списке для доната не предлагается, хотя для
    обычных оплат он есть."""
    cfg = replace(
        CONFIG,
        rollypay_enabled=True,
        rollypay_api_key="k",
    )
    donation = keyboards.providers_menu(cfg, purpose="donation", target="100")
    donation_cbs = [
        b.callback_data for row in donation.inline_keyboard for b in row if b.callback_data
    ]
    assert "pay:donation:rollypay:100" not in donation_cbs

    topup = keyboards.providers_menu(cfg, purpose="topup", target="100")
    topup_cbs = [
        b.callback_data for row in topup.inline_keyboard for b in row if b.callback_data
    ]
    assert "pay:topup:rollypay:100" in topup_cbs


def test_donation_purpose_is_not_plan() -> None:
    from app.handlers import _purpose_of
    from shared.db.models import PaymentPurpose

    assert _purpose_of("donation") is PaymentPurpose.DONATION


def test_profile_menu_has_full_subscription_actions() -> None:
    markup = keyboards.profile_menu(
        CONFIG,
        has_subscription=True,
        subscription_id=7,
        auto_renew=True,
        can_buy_traffic=True,
        balance_kopeks=15000,
    )
    labels = [b.text for row in markup.inline_keyboard for b in row]
    callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "Продлить подписку" in labels
    assert "Устройства" in labels
    assert "История покупок" in labels
    assert "Баланс: 150 ₽" in labels
    assert "Автоплатёж: Вкл" in labels
    assert "Докупить трафик" in labels
    assert "Подключиться" not in labels
    assert "QR-код" not in labels
    assert "Скачать конфиг" not in labels
    assert "renewsub:7" in callbacks
    assert "subdevices:7" in callbacks
    assert "subautorenew:7" in callbacks
    assert "subtraffic:7" in callbacks
    assert "menu" in callbacks


def test_profile_menu_without_subscription_has_no_subscription_actions() -> None:
    markup = keyboards.profile_menu(CONFIG)
    labels = [b.text for row in markup.inline_keyboard for b in row]
    callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "Продлить подписку" not in labels
    assert "Устройства" not in labels
    assert "История покупок" in labels
    assert "Баланс: 0 ₽" in labels
    assert "menu" in callbacks


def test_profile_menu_hides_balance_features_when_balance_disabled() -> None:
    cfg = replace(CONFIG, menu_hidden=frozenset({"balance", "history"}))
    markup = keyboards.profile_menu(
        cfg,
        has_subscription=True,
        subscription_id=7,
        auto_renew=True,
        can_buy_traffic=True,
    )
    labels = [b.text for row in markup.inline_keyboard for b in row]
    assert not any(text.startswith("Баланс") for text in labels)
    assert "История покупок" not in labels
    assert "Автоплатёж: Вкл" not in labels
    assert "Продлить подписку" in labels
    assert "Устройства" in labels
    assert "Докупить трафик" in labels


def test_referral_button_named_as_requested() -> None:
    labels = [
        b.text
        for row in keyboards.main_menu(
            CONFIG, trial_available=False, has_subscription=True, can_connect=True
        ).inline_keyboard
        for b in row
    ]
    assert "Рефералка" in labels


# ── Нижняя клавиатура ─────────────────────────────────────────────────
def test_reply_keyboard_has_menu_and_help() -> None:
    kb = keyboards.reply_menu()
    labels = [b.text for row in kb.keyboard for b in row]
    assert labels == [keyboards.BTN_MENU, keyboards.BTN_HELP]
    assert kb.resize_keyboard is True
    assert kb.is_persistent is True


# ── Редиректор подписки ───────────────────────────────────────────────
SUB_URL = "https://sub.example.com/abcdef123456"


def test_connect_url_without_redirect_is_the_subscription_link() -> None:
    """Пока страницы-редиректора нет, кнопка ведёт на саму подписку —
    рабочее поведение, а не заглушка."""
    for app in ("happ", "incy"):
        assert connection.connect_url(app, SUB_URL, via_redirect=False) == SUB_URL


def test_connect_url_wraps_deep_link_into_https_page() -> None:
    from urllib.parse import parse_qs, urlsplit

    for app, prefix in (("happ", "happ://add/"), ("incy", "incy://import/")):
        url = connection.connect_url(app, SUB_URL, via_redirect=True)
        parts = urlsplit(url)
        # Страница живёт на домене подписок, а не на домене панели.
        assert parts.scheme == "https"
        assert parts.netloc == "sub.example.com"
        assert parts.path == "/miniapp/redirect.html"
        target = parse_qs(parts.query)["url"][0]
        assert target == prefix + SUB_URL
        # Схема приложения обязана быть закодирована, иначе Telegram
        # обрежет ссылку на «://».
        assert "://" not in parts.query.split("url=", 1)[1]


def test_bot_link_passes_the_pages_own_allowlist() -> None:
    """Сверяем ссылку бота с проверкой, зашитой в redirect.html: если они
    разойдутся, пользователь увидит «Некорректная ссылка»."""
    import pathlib
    import re
    from urllib.parse import parse_qs, urlsplit

    page = pathlib.Path(__file__).resolve().parents[2] / "deploy/subscription-redirect/redirect.html"
    domain = re.search(r"var domain = '([^']+)'", page.read_text()).group(1)
    assert domain.endswith("/"), "домен в странице должен заканчиваться слэшем"

    subscription = domain + "abcdef123456"
    for app, prefix in (("happ", "happ://add/"), ("incy", "incy://import/")):
        url = connection.connect_url(app, subscription, via_redirect=True)
        target = parse_qs(urlsplit(url).query)["url"][0]
        assert target.startswith(prefix + domain)


def test_redirect_page_rejects_foreign_targets() -> None:
    """Параметр url приходит снаружи: чужой адрес должен отсекаться."""
    import pathlib
    import re

    page = pathlib.Path(__file__).resolve().parents[2] / "deploy/subscription-redirect/redirect.html"
    text = page.read_text()
    domain = re.search(r"var domain = '([^']+)'", text).group(1)

    def allowed(target: str) -> bool:
        return target.startswith("happ://add/" + domain) or target.startswith(
            "incy://import/" + domain
        )

    assert not allowed("https://evil.example/steal")
    assert not allowed("happ://add/https://evil.example/x")
    assert not allowed("javascript:alert(1)")
    assert not allowed("test")
    assert allowed("happ://add/" + domain + "key")


def test_instruction_keyboard_uses_redirect_when_enabled() -> None:
    def connect_button(via_redirect: bool) -> str:
        markup = connection.instruction_keyboard(
            7, "ios", "happ", SUB_URL, via_redirect=via_redirect
        )
        return next(
            b.url for row in markup.inline_keyboard for b in row if b.text == "Подключиться"
        )

    assert connect_button(False) == SUB_URL
    assert connect_button(True).startswith("https://sub.example.com/miniapp/redirect.html?url=")


def test_traffic_button_hidden_without_packages() -> None:
    """Кнопки в никуда быть не должно: нет пакетов — нет кнопки."""
    labels = [
        b.text
        for row in keyboards.profile_menu(
            CONFIG, has_subscription=True, subscription_id=7, auto_renew=True, can_buy_traffic=False
        ).inline_keyboard
        for b in row
    ]
    assert "Докупить трафик" not in labels
    with_traffic = [
        b.text
        for row in keyboards.profile_menu(
            CONFIG, has_subscription=True, subscription_id=7, auto_renew=True, can_buy_traffic=True
        ).inline_keyboard
        for b in row
    ]
    assert "Докупить трафик" in with_traffic


def test_topup_amounts_have_no_icons() -> None:
    """Иконка уместна у способа оплаты, а не у каждой суммы пополнения."""
    rows = keyboards.wallet_menu(CONFIG).inline_keyboard
    for row in rows:
        for button in row:
            if button.text.startswith("+") or button.text == "Другая сумма":
                assert getattr(button, "icon_custom_emoji_id", None) is None, button.text


def test_payment_methods_use_the_sbp_icon() -> None:
    from app.icons import ICONS

    markup = keyboards.providers_menu(PREMIUM, purpose="plan", target="1")
    sbp = next(b for row in markup.inline_keyboard for b in row if "СБП" in b.text)
    assert sbp.icon_custom_emoji_id == ICONS["sbp"].emoji_id


def test_every_handler_declares_what_it_uses() -> None:
    """Массовые правки легко оставляют хендлер без `config` — тогда экран
    падает в общий обработчик ошибок с «Что-то пошло не так»."""
    import ast
    import pathlib

    for path in ("app/handlers.py", "app/admin.py"):
        source = pathlib.Path(__file__).resolve().parents[1] / path
        tree = ast.parse(source.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)):
                continue
            params = {a.arg for a in node.args.args} | {a.arg for a in node.args.kwonlyargs}
            bound = set(params)
            for inner in ast.walk(node):
                if isinstance(inner, ast.Assign):
                    bound |= {t.id for t in inner.targets if isinstance(t, ast.Name)}
                elif isinstance(inner, (ast.AnnAssign, ast.AugAssign)) and isinstance(
                    inner.target, ast.Name
                ):
                    bound.add(inner.target.id)
                elif isinstance(inner, (ast.With, ast.AsyncWith)):
                    bound |= {
                        i.optional_vars.id
                        for i in inner.items
                        if isinstance(i.optional_vars, ast.Name)
                    }
            used = {
                n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
            }
            for name in ("config", "state", "bot"):
                assert not (name in used and name not in bound), (
                    f"{path}:{node.lineno} {node.name}() использует «{name}», но не принимает его"
                )


def test_balance_uses_wallet_icon_not_a_card() -> None:
    """У баланса кошелёк; карта уместна только у способов оплаты."""
    from app.icons import ICONS

    assert ICONS["balance"].emoji_id == ICONS["wallet"].emoji_id
    assert ICONS["balance"].emoji_id != ICONS["card"].emoji_id
    assert ICONS["balance"].placeholder == "👛"  # «Кошелёк» из набора

    balance = next(
        b
        for row in keyboards.profile_menu(PREMIUM).inline_keyboard
        for b in row
        if b.text.startswith("Баланс:")
    )
    assert balance.icon_custom_emoji_id == ICONS["wallet"].emoji_id


# ── Картинка над экранами ─────────────────────────────────────────────
class _FakeMessage:
    """Сообщение Telegram ровно в том объёме, который трогает app/ui.py."""

    def __init__(self, *, photo=None, text="старый текст"):
        self.photo = photo
        self.text = text
        self.caption = "старая подпись" if photo else None
        self.calls: list[tuple[str, str]] = []

    async def edit_text(self, text, reply_markup=None, **kw):
        self.calls.append(("edit_text", text))

    async def edit_caption(self, caption=None, reply_markup=None, **kw):
        self.calls.append(("edit_caption", caption))

    async def edit_media(self, media, reply_markup=None, **kw):
        self.calls.append(("edit_media", getattr(media, "caption", None)))
        # Telegram возвращает уже изменённое сообщение с новой картинкой.
        return _FakeMessage(photo=[_FakePhoto("edited-file-id")])

    async def answer(self, text, reply_markup=None, **kw):
        self.calls.append(("answer", text))
        return _FakeMessage(text=text)

    async def answer_photo(self, photo, caption=None, reply_markup=None, **kw):
        self.calls.append(("answer_photo", caption))
        sent = _FakeMessage(photo=[_FakePhoto()])
        return sent

    async def delete(self):
        self.calls.append(("delete", ""))


class _FakePhoto:
    def __init__(self, file_id: str = "cached-file-id"):
        self.file_id = file_id


async def test_screen_without_photo_edits_text() -> None:
    from app import ui

    msg = _FakeMessage()
    await ui.safe_edit(msg, "привет", None, photo=None)
    assert msg.calls == [("edit_text", "привет")]


async def test_screen_with_photo_edits_caption() -> None:
    """Своё фото у каждого сообщения: подпись и картинка меняются вместе,
    поэтому экран обновляется целиком (`edit_media`). Если это то же самое
    фото, что уже показано, хватит одной подписи — см. тест ниже."""
    from app import ui

    ui.reset_photo_cache()
    msg = _FakeMessage(photo=[_FakePhoto()])
    await ui.safe_edit(msg, "привет", None, photo="/app/uploads/menu.jpg")
    assert [call[0] for call in msg.calls] == ["edit_media"]
    assert msg.calls[0][1] == "привет"

    # file_id этого фото уже известен и совпадает с текущим — подпись.
    ui.reset_photo_cache()
    ui._file_ids["/app/uploads/menu.jpg"] = msg.photo[-1].file_id
    same = _FakeMessage(photo=[_FakePhoto()])
    await ui.safe_edit(same, "привет", None, photo="/app/uploads/menu.jpg")
    assert same.calls == [("edit_caption", "привет")]


async def test_photo_edit_does_not_cache_old_message_photo() -> None:
    """После замены фото (QR → меню) в кэш должен попасть file_id меню,
    а не старой картинки из message.photo, иначе бот показывает QR везде."""
    from app import ui

    ui.reset_photo_cache()
    path = "/app/uploads/menu.jpg"
    ui._file_ids[path] = "menu-file-id"
    msg = _FakeMessage(photo=[_FakePhoto("qr-file-id")])

    await ui.safe_edit(msg, "меню", None, photo=path)

    assert ui._file_ids[path] == "edited-file-id"
    ui.reset_photo_cache()


async def test_text_message_is_replaced_when_photo_appears() -> None:
    """Тип сообщения Telegram менять не даёт — старое удаляется."""
    from app import ui

    ui.reset_photo_cache()
    msg = _FakeMessage()
    await ui.safe_edit(msg, "привет", None, photo="/app/uploads/menu.jpg")
    assert [c[0] for c in msg.calls] == ["delete", "answer_photo"]


async def test_long_screen_falls_back_to_text() -> None:
    """Подпись к фото — 1024 символа. Длинный экран должен уйти текстом,
    иначе Telegram отвергнет отправку целиком."""
    from app import ui

    long_text = "я" * (ui.MAX_CAPTION + 1)
    assert not ui.fits_caption(long_text)

    msg = _FakeMessage(photo=[_FakePhoto()])
    await ui.safe_edit(msg, long_text, None, photo="/app/uploads/menu.jpg")
    assert [c[0] for c in msg.calls] == ["delete", "answer"]


async def test_connection_instructions_fit_or_fall_back_cleanly() -> None:
    """Инструкции по подключению длиннее подписи — проверяем, что это
    осознанно, а не случайно проходит по границе."""
    from app import ui

    url = "https://sub.example.com/abcdef123456"
    for device in connection.APPS:
        for app in ("incy", "happ"):
            text = connection.instruction_text(device, app)
            assert len(text) <= 4096  # обычное сообщение вмещает
            if not ui.fits_caption(text):
                msg = _FakeMessage(photo=[_FakePhoto()])
                await ui.safe_edit(msg, text, None, photo="/app/uploads/menu.jpg")
                assert [c[0] for c in msg.calls] == ["delete", "answer"]


async def test_photo_file_id_is_reused() -> None:
    """Второй раз шлём file_id, а не сам файл — иначе каждый экран грузил
    бы картинку заново."""
    from app import ui

    ui.reset_photo_cache()
    path = "/app/uploads/menu.jpg"
    first = _FakeMessage()
    await ui.send_screen(first, "экран", None, photo=path)
    assert ui._file_ids[path] == "cached-file-id"
    assert ui._photo_input(path) == "cached-file-id"

    ui.reset_photo_cache(path)
    assert path not in ui._file_ids


PREMIUM = replace(CONFIG, emoji_mode=EmojiMode.PREMIUM)


def test_plain_mode_has_no_button_icons() -> None:
    """Галочка «премиум-эмодзи» выключена — кнопки без иконок: без Premium у
    владельца бота Telegram их всё равно не покажет."""
    markup = keyboards.main_menu(
        CONFIG, trial_available=True, has_subscription=True, can_connect=True
    )
    assert all(b.icon_custom_emoji_id is None for row in markup.inline_keyboard for b in row)
    premium = keyboards.main_menu(
        PREMIUM, trial_available=True, has_subscription=True, can_connect=True
    )
    assert any(b.icon_custom_emoji_id for row in premium.inline_keyboard for b in row)


# ── Фото отдельных сообщений ──────────────────────────────────────────
def test_message_photo_falls_back_to_menu_photo(tmp_path, monkeypatch) -> None:
    from app import config as config_module

    monkeypatch.setattr(config_module, "MENU_PHOTO_DIR", str(tmp_path))
    (tmp_path / "menu.png").write_bytes(b"x")
    (tmp_path / "plan.png").write_bytes(b"x")

    config = replace(CONFIG, menu_photo="menu.png")
    # Ключ без своего файла наследует общую картинку.
    assert config.message_photo_path("expired") == str(tmp_path / "menu.png")

    with_own = replace(config, message_photos={"expired": "plan.png"})
    assert with_own.message_photo_path("expired") == str(tmp_path / "plan.png")
    assert with_own.message_photo_path("trial_granted") == str(tmp_path / "menu.png")

    # Файл пропал с диска — просто без картинки, а не ошибка у клиента.
    (tmp_path / "plan.png").unlink()
    assert with_own.message_photo_path("expired") == str(tmp_path / "menu.png")


async def test_switching_screen_replaces_the_photo() -> None:
    """Подпись меняется вместе с экраном: картинку тоже нужно подменить,
    иначе у клиента осталась бы картинка предыдущего сообщения."""
    from app import ui

    ui.reset_photo_cache()
    msg = _FakeMessage(photo=[_FakePhoto()])
    await ui.safe_edit(msg, "новый экран", None, photo="/app/uploads/text-expired-1.png")
    assert [c[0] for c in msg.calls] == ["edit_media"]

    # То же самое фото — достаточно поменять подпись.
    ui.reset_photo_cache()
    ui._file_ids["/app/uploads/text-expired-1.png"] = msg.photo[-1].file_id
    again = _FakeMessage(photo=[_FakePhoto()])
    await ui.safe_edit(again, "другой текст", None, photo="/app/uploads/text-expired-1.png")
    assert [c[0] for c in again.calls] == ["edit_caption"]


async def test_send_to_chat_uses_photo_caption_and_falls_back() -> None:
    from app import ui

    class _FakeBot:
        def __init__(self):
            self.calls: list[tuple[str, str | None]] = []

        async def send_photo(self, chat_id, photo, caption=None, **kw):
            self.calls.append(("send_photo", caption))
            return _FakeMessage(photo=[_FakePhoto()])

        async def send_message(self, chat_id, text, **kw):
            self.calls.append(("send_message", text))

    ui.reset_photo_cache()
    bot = _FakeBot()
    await ui.send_to_chat(bot, 1, "напоминание", photo="/app/uploads/menu.png")
    assert bot.calls == [("send_photo", "напоминание")]

    # Длинный текст в подпись не влезает — уходит обычным сообщением.
    bot = _FakeBot()
    long_text = "я" * (ui.MAX_CAPTION + 1)
    await ui.send_to_chat(bot, 1, long_text, photo="/app/uploads/menu.png")
    assert bot.calls == [("send_message", long_text)]

    # Без фото — тоже обычное сообщение.
    bot = _FakeBot()
    await ui.send_to_chat(bot, 1, "текст", photo=None)
    assert bot.calls == [("send_message", "текст")]


def test_caption_limit_counts_visible_text_not_markup() -> None:
    """Telegram считает длину подписи по видимому тексту: HTML-теги и
    ссылки в лимит не входят. Иначе длинная разметка «влезала» бы у нас,
    а Telegram отклонил бы сообщение целиком."""
    from app import ui

    visible = "я" * ui.MAX_CAPTION
    # Много разметки, но видимый текст ровно в лимит — влезает.
    assert ui.fits_caption(f"<b>{visible}</b>" + "<i></i>" * 500)
    # Один лишний видимый символ — уже нет.
    assert not ui.fits_caption(f"<b>{visible}!</b>")
    # HTML-сущности тоже один символ каждая.
    assert ui.visible_length("&lt;&gt;&amp;") == 3
