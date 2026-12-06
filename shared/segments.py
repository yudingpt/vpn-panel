"""Сегменты получателей рассылки.

Общий модуль: панель считает по нему предварительный размер сегмента,
бот — реальный список получателей при отправке. Одна реализация исключает
расхождение между «увидели ~120» и «отправили 150».
"""

import os
from datetime import UTC, datetime

from sqlalchemy import exists, false, select
from sqlalchemy.sql import Select

from shared.db.models import BotUser, BroadcastSegment, Purchase

# Временный тестовый сегмент «Только я» — владелец панели. Удалить после
# проверки. Чей это аккаунт, код не знает: реальный Telegram ID берётся из
# переменной окружения (в .env на сервере, в репозиторий не попадает),
# чтобы личный ID не утёк в публичный репозиторий. Не задана — сегмент пуст.
ONLY_ME_ENV = "VPN_PANEL_TEST_TELEGRAM_ID"


def only_me_telegram_id() -> int | None:
    """Telegram ID владельца для тестового сегмента «Только я» или None."""
    raw = os.environ.get(ONLY_ME_ENV, "").strip()
    return int(raw) if raw.isdigit() else None


# Сегменты, доступные для новых рассылок. ONLY_ME остаётся только для
# отображения старых тестовых рассылок и больше не выбирается.
SELECTABLE_SEGMENTS = (
    BroadcastSegment.ALL,
    BroadcastSegment.ACTIVE,
    BroadcastSegment.EXPIRED,
    BroadcastSegment.NO_PURCHASE,
)


def recipients_query(segment: BroadcastSegment) -> Select:
    """select(BotUser), отфильтрованный по сегменту.

    Заблокировавшие бота и забаненные исключаются всегда — рассылка на них
    не долетит и только тратит время воркера.
    """
    query = select(BotUser).where(
        BotUser.has_stopped_bot.is_(False), BotUser.is_blocked.is_(False)
    )
    now = datetime.now(UTC)

    if segment is BroadcastSegment.ACTIVE:
        return query.where(BotUser.expire_at.is_not(None), BotUser.expire_at > now)

    if segment is BroadcastSegment.EXPIRED:
        return query.where(BotUser.expire_at.is_not(None), BotUser.expire_at <= now)

    if segment is BroadcastSegment.ONLY_ME:
        telegram_id = only_me_telegram_id()
        if telegram_id is None:
            return query.where(false())
        return query.where(BotUser.telegram_id == telegram_id)

    if segment is BroadcastSegment.NO_PURCHASE:
        # Триал не считается покупкой — цель сегмента как раз в том, чтобы
        # подтолкнуть попробовавших триал к первой оплате.
        paid_exists = exists(
            select(Purchase.id).where(
                Purchase.user_id == BotUser.id,
                Purchase.source != "trial",
                # Бонус рассылки и админские дни — не оплата.
                ~Purchase.source.like("broadcast:%"),
                ~Purchase.source.like("admin_days%"),
            )
        )
        return query.where(~paid_exists)

    return query  # BroadcastSegment.ALL
