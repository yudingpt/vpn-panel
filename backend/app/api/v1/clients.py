"""Клиенты Telegram-бота: карточка, баланс и персональные тарифы.

Раздел «Пользователи» панели показывает аккаунты Remnawave; здесь — сами
люди из бота: их кошелёк, ключи, покупки. Отсюда админ вручную начисляет
или списывает баланс (с причиной — она видна в истории) и заводит клиенту
персональный тариф со своей ценой, сроком и лимитом устройств.
"""

import html
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import delete as sa_delete
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentAdmin, DbSession
from app.api.v1.bot import PlanIn, PlanOut, _plan_out, ensure_no_open_payments
from app.services import telegram
from app.services.remnawave_provider import Remnawave
from shared.crypto import decrypt
from shared.db.models import (
    AuditLog,
    BotConfig,
    BotSubscription,
    BotUser,
    Payment,
    Plan,
    Purchase,
    Wallet,
    WalletTransaction,
)
from shared.panel import panel_name
from shared.remnawave import RemnawaveError

router = APIRouter(prefix="/bot/clients", tags=["clients"])


class ClientRow(BaseModel):
    id: int
    telegram_id: int
    username: str | None
    first_name: str | None
    balance_rub: float
    subscriptions: int
    expire_at: datetime | None
    created_at: datetime
    last_seen_at: datetime | None
    has_stopped_bot: bool
    # Заблокирован администратором: бот не отвечает ему и не выдаёт доступ.
    is_blocked: bool = False


class ClientPage(BaseModel):
    items: list[ClientRow]
    total: int


class SubscriptionOut(BaseModel):
    id: int
    username: str
    expire_at: datetime | None
    subscription_url: str | None


class TransactionOut(BaseModel):
    id: int
    amount_rub: float
    type: str
    description: str | None
    created_at: datetime


class PurchaseOut(BaseModel):
    id: int
    days: int
    amount_rub: float
    source: str
    created_at: datetime


class ClientDetail(ClientRow):
    pending_discount_percent: int
    subscriptions_list: list[SubscriptionOut]
    transactions: list[TransactionOut]
    purchases: list[PurchaseOut]
    personal_plans: list[PlanOut]


def _audit(db, admin, action: str, request: Request, target: str, **details) -> None:
    db.add(
        AuditLog(
            admin_id=admin.id,
            action=action,
            target=target,
            details=details or None,
            ip=request.client.host if request.client else None,
            created_at=datetime.now(UTC),
        )
    )


async def _get_user(db: AsyncSession, client_id: int) -> BotUser:
    user = await db.get(BotUser, client_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Клиент не найден")
    return user


@router.get("", response_model=ClientPage)
async def list_clients(
    admin: CurrentAdmin,
    db: DbSession,
    search: str = Query("", max_length=64),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
) -> ClientPage:
    subs_count = (
        select(BotSubscription.user_id, func.count(BotSubscription.id).label("n"))
        .group_by(BotSubscription.user_id)
        .subquery()
    )
    query = (
        select(BotUser, Wallet.balance_kopeks, subs_count.c.n)
        .outerjoin(Wallet, Wallet.user_id == BotUser.id)
        .outerjoin(subs_count, subs_count.c.user_id == BotUser.id)
    )
    term = search.strip().lstrip("@")
    if term:
        conditions = [
            BotUser.username.ilike(f"%{term}%"),
            BotUser.first_name.ilike(f"%{term}%"),
        ]
        if term.isdigit():
            conditions.append(BotUser.telegram_id == int(term))
        query = query.where(or_(*conditions))

    total = await db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = await db.execute(
        query.order_by(BotUser.created_at.desc()).offset(offset).limit(limit)
    )
    return ClientPage(
        items=[_row(user, balance or 0, n or 0) for user, balance, n in rows],
        total=total,
    )


def _row(user: BotUser, balance_kopeks: int, subscriptions: int) -> ClientRow:
    return ClientRow(
        id=user.id,
        telegram_id=user.telegram_id,
        username=user.username,
        first_name=user.first_name,
        balance_rub=balance_kopeks / 100,
        subscriptions=subscriptions,
        expire_at=user.expire_at,
        created_at=user.created_at,
        last_seen_at=user.last_seen_at,
        has_stopped_bot=user.has_stopped_bot,
        is_blocked=user.is_blocked,
    )


async def _detail(db: AsyncSession, user: BotUser) -> ClientDetail:
    wallet = await db.scalar(select(Wallet).where(Wallet.user_id == user.id))
    subs = list(
        await db.scalars(
            select(BotSubscription)
            .where(BotSubscription.user_id == user.id)
            .order_by(BotSubscription.created_at.desc())
        )
    )
    transactions = []
    if wallet is not None:
        transactions = list(
            await db.scalars(
                select(WalletTransaction)
                .where(WalletTransaction.wallet_id == wallet.id)
                .order_by(WalletTransaction.created_at.desc(), WalletTransaction.id.desc())
                .limit(100)
            )
        )
    purchases = list(
        await db.scalars(
            select(Purchase)
            .where(Purchase.user_id == user.id)
            .order_by(Purchase.created_at.desc(), Purchase.id.desc())
            .limit(50)
        )
    )
    plans = list(
        await db.scalars(
            select(Plan).where(Plan.owner_user_id == user.id).order_by(Plan.sort_order, Plan.days)
        )
    )
    base = _row(user, wallet.balance_kopeks if wallet else 0, len(subs))
    return ClientDetail(
        **base.model_dump(),
        pending_discount_percent=user.discount_percent or 0,
        subscriptions_list=[
            SubscriptionOut(
                id=s.id,
                username=s.username,
                expire_at=s.expire_at,
                subscription_url=s.subscription_url,
            )
            for s in subs
        ],
        transactions=[
            TransactionOut(
                id=t.id,
                amount_rub=t.amount_kopeks / 100,
                type=str(t.type),
                description=t.description,
                created_at=t.created_at,
            )
            for t in transactions
        ],
        purchases=[
            PurchaseOut(
                id=p.id,
                days=p.days,
                amount_rub=p.amount_kopeks / 100,
                source=p.source,
                created_at=p.created_at,
            )
            for p in purchases
        ],
        personal_plans=[_plan_out(p) for p in plans],
    )


@router.get("/{client_id}", response_model=ClientDetail)
async def get_client(client_id: int, admin: CurrentAdmin, db: DbSession) -> ClientDetail:
    return await _detail(db, await _get_user(db, client_id))


# ── Дни подписки ──────────────────────────────────────────────────────
class DaysIn(BaseModel):
    # Положительное — начислить, отрицательное — списать.
    days: int = Field(ge=-3650, le=3650)
    reason: str = Field(min_length=1, max_length=200)
    notify: bool = True


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


@router.post("/{client_id}/days", response_model=ClientDetail)
async def adjust_days(
    client_id: int,
    data: DaysIn,
    admin: CurrentAdmin,
    db: DbSession,
    client: Remnawave,
    request: Request,
) -> ClientDetail:
    if data.days == 0:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Укажите количество дней")

    user = await _get_user(db, client_id)
    subs = list(
        await db.scalars(
            select(BotSubscription).where(BotSubscription.user_id == user.id)
        )
    )
    # Бессрочные ключи не участвуют в выборе: datetime.max «выигрывал» бы
    # сравнение, и срочная правка молча превращала бессрочный ключ в срочный.
    dated = [s for s in subs if _aware(s.expire_at) is not None]
    if subs and not dated:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Бессрочная подписка: дни к ней не применяются",
        )
    sub = max(dated, key=lambda s: _aware(s.expire_at)) if dated else None
    ref = sub.remote_ref if sub is not None else user.remnawave_uuid
    current = _aware(sub.expire_at if sub is not None else user.expire_at)

    if ref is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "У клиента нет ключа — сначала создайте подписку",
        )
    if current is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Бессрочная подписка: дни к ней не применяются",
        )

    now = datetime.now(UTC)
    if data.days > 0:
        base = current if current > now else now
        target = base + timedelta(days=data.days)
    else:
        target = current - timedelta(days=abs(data.days))
        if target <= now:
            target = now

    try:
        remote = await client.extend_expiration(ref, target)
        await client.set_status(ref, "ACTIVE" if target > now else "EXPIRED")
    except RemnawaveError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"Не удалось изменить срок в {panel_name()}: {exc}",
        ) from None

    new_expire = _aware(remote.expire_at) or target
    user.expire_at = new_expire
    user.subscription_url = remote.subscription_url or user.subscription_url
    if sub is not None:
        sub.expire_at = new_expire
        sub.subscription_url = user.subscription_url

    reason = data.reason.strip()
    db.add(
        Purchase(
            user_id=user.id,
            subscription_id=sub.id if sub is not None else None,
            days=data.days,
            amount_kopeks=0,
            source="admin_days" if data.days > 0 else "admin_days_remove",
            expire_at=new_expire,
        )
    )
    _audit(
        db,
        admin,
        "client.days",
        request,
        str(user.telegram_id),
        days=data.days,
        reason=reason,
        expire_at=new_expire.isoformat(),
    )
    await db.flush()

    if data.notify:
        if data.days > 0:
            action = f"Начислено <b>{data.days}</b> дн."
        elif new_expire <= now:
            action = f"Списано <b>{abs(data.days)}</b> дн. Подписка закончилась."
        else:
            action = f"Списано <b>{abs(data.days)}</b> дн."
        await _notify(
            db,
            user,
            (
                f"📅 {action}\n"
                f"Действует до: <b>{new_expire.strftime('%d.%m.%Y')}</b>\n"
                f"Причина: {html.escape(reason)}"
            ),
        )
    return await _detail(db, user)


async def _notify(db: AsyncSession, user: BotUser, text: str) -> None:
    """Пишет клиенту от имени бота. Не получилось (бот выключен, клиент его
    заблокировал) — операция всё равно проходит, это лишь уведомление."""
    row = await db.get(BotConfig, 1)
    if row is None or not row.token_encrypted:
        return
    try:
        await telegram.send_message(
            decrypt(row.token_encrypted),
            user.telegram_id,
            text,
            reply_markup={
                "inline_keyboard": [
                    [{"text": "Главное меню", "callback_data": "menu"}]
                ]
            },
        )
    except telegram.TelegramError:
        pass


# ── Блокировка ────────────────────────────────────────────────────────
class BlockIn(BaseModel):
    blocked: bool


@router.post("/{client_id}/block", response_model=ClientDetail)
async def set_blocked(
    client_id: int, data: BlockIn, admin: CurrentAdmin, db: DbSession, request: Request
) -> ClientDetail:
    """Бан в боте: заблокированному бот не отвечает, триал и покупки ему
    недоступны, рассылки и напоминания не приходят. Уже выданные ключи не
    трогает — их при необходимости отключают в разделе «Пользователи»."""
    user = await _get_user(db, client_id)
    user.is_blocked = data.blocked
    _audit(
        db, admin, "client.block" if data.blocked else "client.unblock", request,
        str(user.telegram_id),
    )
    await db.flush()
    return await _detail(db, user)


# ── Персональные тарифы ───────────────────────────────────────────────
async def _own_plan(db: AsyncSession, user: BotUser, plan_id: int) -> Plan:
    plan = await db.get(Plan, plan_id)
    if plan is None or plan.owner_user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Тариф не найден")
    return plan


def _apply(plan: Plan, data: PlanIn) -> None:
    plan.title = data.title
    plan.days = data.days
    plan.price_kopeks = round(data.price_rub * 100)
    plan.squad_uuids = data.squad_uuids
    plan.hwid_limit = data.hwid_limit
    plan.traffic_limit_bytes = data.traffic_limit_bytes
    # Категории — вкладки общего меню; персональный тариф показывается
    # отдельно, сверху списка, поэтому категория ему не нужна.
    plan.category_id = None
    plan.is_active = data.is_active
    plan.sort_order = data.sort_order


@router.post(
    "/{client_id}/plans", response_model=PlanOut, status_code=status.HTTP_201_CREATED
)
async def create_personal_plan(
    client_id: int, data: PlanIn, admin: CurrentAdmin, db: DbSession, request: Request
) -> PlanOut:
    user = await _get_user(db, client_id)
    plan = Plan(owner_user_id=user.id, title=data.title, days=data.days, price_kopeks=0)
    _apply(plan, data)
    db.add(plan)
    _audit(db, admin, "client.plan.create", request, str(user.telegram_id), title=data.title)
    await db.flush()
    return _plan_out(plan)


@router.put("/{client_id}/plans/{plan_id}", response_model=PlanOut)
async def update_personal_plan(
    client_id: int,
    plan_id: int,
    data: PlanIn,
    admin: CurrentAdmin,
    db: DbSession,
    request: Request,
) -> PlanOut:
    user = await _get_user(db, client_id)
    plan = await _own_plan(db, user, plan_id)
    _apply(plan, data)
    _audit(db, admin, "client.plan.update", request, str(user.telegram_id), plan_id=plan_id)
    await db.flush()
    return _plan_out(plan)


@router.delete("/{client_id}/plans/{plan_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_personal_plan(
    client_id: int, plan_id: int, admin: CurrentAdmin, db: DbSession, request: Request
) -> None:
    user = await _get_user(db, client_id)
    plan = await _own_plan(db, user, plan_id)
    await ensure_no_open_payments(db, Payment.plan_id == plan.id, "тарифу")
    await db.delete(plan)
    _audit(db, admin, "client.plan.delete", request, str(user.telegram_id), plan_id=plan_id)


# ── Удаление клиента ──────────────────────────────────────────────────
@router.delete("/{client_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_client(
    client_id: int,
    admin: CurrentAdmin,
    db: DbSession,
    request: Request,
    with_keys: bool = Query(True, description="Удалить и его ключи в Remnawave"),
) -> None:
    """Удаляет клиента бота вместе с балансом, историей и персональными
    тарифами. with_keys — заодно удалить его аккаунты в Remnawave, иначе
    VPN у него продолжит работать до конца срока."""
    user = await _get_user(db, client_id)
    keys = list(
        await db.scalars(select(BotSubscription).where(BotSubscription.user_id == user.id))
    )
    failed = []
    if with_keys and keys:
        from app.services.remnawave_provider import get_client
        from shared.remnawave import RemnawaveError

        remnawave = await get_client(db)
        for key in keys:
            try:
                await remnawave.delete_user(key.remote_ref)
            except RemnawaveError as exc:
                if exc.status_code != 404:
                    failed.append(f"{key.username}: {exc}")
    if failed:
        # Клиента не удаляем: иначе потеряли бы связь с ключами, которые
        # остались в Remnawave и продолжают работать.
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            "Не удалось удалить ключи в Remnawave: " + "; ".join(failed),
        )
    _audit(
        db, admin, "client.delete", request, str(user.telegram_id),
        keys=len(keys), with_keys=with_keys,
    )
    # Одним DELETE: подписки, кошелёк, платежи и прочее удалит каскад в
    # самой БД. ORM-каскад в async-сессии лениво грузил бы связи и падал.
    await db.execute(sa_delete(BotUser).where(BotUser.id == user.id))
