"""Низкий баланс для автопродления.

Два разных сценария:
- при включении автоплатежа — отдельное сообщение «Низкий баланс» с картинкой;
- в обычное напоминание об окончании подписки (3 дня / 1 день) добавляется
  первая строка, если на балансе есть деньги, но меньше минимального тарифа.
"""

import logging

from aiogram.exceptions import TelegramForbiddenError
from sqlalchemy import select

from app import texts, ui
from app.config import Config, format_rub
from shared.db.models import BotSubscription, BotUser, Plan, Wallet

log = logging.getLogger("bot.low_balance")

LOW_BALANCE_HEADER = "<b>СРЕДСТВ НА БАЛАНСЕ ДЛЯ АВТОПРОДЛЕНИЯ НЕДОСТАТОЧНО</b>"


async def warning_prefix(db, config: Config, user: BotUser) -> str | None:
    """Первая строка для напоминания об окончании.

    Только если баланс включён в панели, автоплатёж включён у активного
    тарифа и на балансе есть деньги, но меньше минимальной цены.
    """
    if not config.shows("balance"):
        return None
    min_price = config.min_plan_price()
    if min_price <= 0:
        return None

    balance = await db.scalar(select(Wallet.balance_kopeks).where(Wallet.user_id == user.id))
    if balance is None or balance <= 0 or balance >= min_price:
        return None

    subscription_id = await db.scalar(
        select(BotSubscription.id)
        .join(Plan, Plan.id == BotSubscription.plan_id)
        .where(
            BotSubscription.user_id == user.id,
            BotSubscription.auto_renew.is_(True),
            Plan.is_active.is_(True),
            BotSubscription.expire_at.is_not(None),
        )
        .limit(1)
    )
    if subscription_id is None:
        return None
    return LOW_BALANCE_HEADER


async def send_on_enable(
    bot, config: Config, user: BotUser, balance: int, min_price: int
) -> bool:
    """Сообщение сразу после включения автоплатежа при нехватке баланса."""
    text = texts.render(
        config.message("low_balance"),
        config.emoji_mode,
        config.premium_emoji,
        balance=format_rub(balance),
        min_price=format_rub(min_price),
    )
    try:
        await ui.send_to_chat(
            bot,
            user.telegram_id,
            text,
            photo=config.message_photo_path("low_balance"),
        )
    except TelegramForbiddenError:
        user.has_stopped_bot = True
        return False
    except Exception as exc:  # noqa: BLE001
        log.warning("Не удалось отправить низкий баланс %s: %s", user.telegram_id, exc)
        return False
    return True
