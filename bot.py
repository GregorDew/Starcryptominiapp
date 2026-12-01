import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    MenuButtonWebApp,
    Message,
    PreCheckoutQuery,
    WebAppInfo,
)

from config import (
    ADMIN_IDS,
    ALL_STAFF_IDS,
    BOT_TOKEN,
    MODERATOR_USERNAME,
    PRICE_BASIC_COURSE,
    PRICE_NEWS_MONTHLY,
    PRICE_PRO_COURSE,
    WEBAPP_URL,
)
from database import (
    create_promo_code,
    delete_purchase_by_id,
    get_active_news_subscribers,
    get_admin_stats,
    get_last_star_payment,
    grant_product,
    mark_promo_code_used,
    save_manual_news_alert,
    update_digest_sent_count,
    upsert_user,
    validate_promo_code,
)
from news_engine import generate_daily_digest

logger = logging.getLogger(__name__)
router = Router()

PRODUCT_TITLES: dict[str, tuple[str, str, int]] = {
    "course_basic": (
        "Базовий курс: Крипто-Старт",
        "22 слайди + 22 детальні розділи з нуля (доступ назавжди)",
        PRICE_BASIC_COURSE,
    ),
    "course_pro": (
        "Продвинутий курс: PRO-Аналіз Ринку",
        "204 слайди, 10 модулів та 64 уроки (доступ назавжди)",
        PRICE_PRO_COURSE,
    ),
    "sub_news_30d": (
        "Підписка: Крипто-Радар Новин (30 днів)",
        "Щоденна фільтрована зводка новин о 12:00 за Києвом + архів",
        PRICE_NEWS_MONTHLY,
    ),
    "test_1_star": (
        "Тестовий платіж (1 ⭐️)",
        "Перевірка оплати Telegram Stars (можна миттєво повернути через /refund)",
        1,
    ),
}


def create_bot() -> Bot | None:
    if not BOT_TOKEN or "EXAMPLE_TOKEN" in BOT_TOKEN:
        logger.warning("BOT_TOKEN не задан в .env — Telegram-бот не запущен (работает только веб-сервер).")
        return None
    return Bot(token=BOT_TOKEN)


def _webapp_keyboard() -> InlineKeyboardMarkup | None:
    if WEBAPP_URL.startswith("https://"):
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="🚀 Відкрити Академію та Радар",
                        web_app=WebAppInfo(url=WEBAPP_URL),
                    )
                ]
            ]
        )
    return None


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    user = message.from_user
    if not user:
        return
    upsert_user(user.id, user.username or "", user.first_name or "")

    mod_line = (
        f"\n🎁 Оплата подарунком / допомога: @{MODERATOR_USERNAME}"
        if MODERATOR_USERNAME
        else ""
    )
    text = (
        f"Вітаю, <b>{user.first_name}</b>! 👋\n\n"
        "Ось це міні-апп, де є базові курси по освоєнню крипти і новини, "
        "щоб можна було регулювати свої ставки.\n\n"
        "🎓 <b>Курси:</b> Базовий (250 ⭐️) та Продвинутий PRO (2000 ⭐️) — "
        "зручний плеєр презентацій прямо всередині Mini App.\n"
        "📡 <b>Новини:</b> щодня о 12:00 за Києвом без прогнозів та шуму (1000 ⭐️/міс)."
        f"{mod_line}\n\n"
        f"🆔 Ваш Telegram ID: <code>{user.id}</code>"
    )
    kb = _webapp_keyboard()
    if not kb:
        text += "\n\n⚙️ <i>Адміністратору: вкажіть публічний HTTPS WEBAPP_URL у файлі .env для кнопки Mini App.</i>"
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.message(Command("myid"))
async def cmd_myid(message: Message) -> None:
    if message.from_user:
        await message.answer(
            f"🆔 Ваш Telegram ID: <code>{message.from_user.id}</code>\n"
            "Надішліть цей ID модератору, якщо оформлюєте персональний спец-код.",
            parse_mode="HTML",
        )


@router.message(Command("mod", "admin"))
async def cmd_staff_help(message: Message) -> None:
    user = message.from_user
    if not user or user.id not in ALL_STAFF_IDS:
        return

    stats = get_admin_stats()
    is_admin = user.id in ADMIN_IDS
    role_name = "Адміністратор" if is_admin else "Модератор"

    text = (
        f"🛡 <b>Панель ({role_name})</b>\n\n"
        f"👥 Користувачів: <b>{stats['users_count']}</b>\n"
        f"📘 Куплено Базових: <b>{stats['basic_buyers']}</b>\n"
        f"📙 Куплено PRO: <b>{stats['pro_buyers']}</b>\n"
        f"📡 Активних підписок на новини: <b>{stats['active_news_subs']}</b>\n"
        f"⭐️ Зібрано зірок: <b>{stats['total_stars_earned']} ⭐️</b>\n"
        f"🔑 Невикористаних кодів: <b>{stats['unused_promo_codes']}</b>\n\n"
        "<b>Створити персональний спец-код (прив'язаний до ID покупця):</b>\n"
        "<code>/gencode USER_ID PRODUCT_ID PRICE_STARS коментар</code>\n\n"
        "Де <code>PRODUCT_ID</code>:\n"
        "• <code>course_basic</code> (Базовий курс)\n"
        "• <code>course_pro</code> (Продвинутий курс)\n"
        "• <code>sub_news_30d</code> (Підписка новини 30 дн.)\n\n"
        "<i>Приклад (подарунок покрив 100%, ціна 0):</i>\n"
        "<code>/gencode 123456789 course_pro 0 Подарунок Ведмідь</code>\n"
        "<i>Приклад (подарунок + знижена ціна 500 зірок):</i>\n"
        "<code>/gencode 123456789 course_pro 500 Подарунок + доплата</code>"
    )
    if is_admin:
        text += (
            "\n\n📰 /sendnews — зібрати й розіслати новини прямо зараз."
            "\n📢 <code>/broadcast Текст</code> — терміново надіслати свою новину всім підписникам."
            "\n💸 /refund — повернути собі останній тестовий платіж у ⭐️."
        )
    await message.answer(text, parse_mode="HTML")


@router.message(Command("broadcast"))
async def cmd_broadcast(message: Message, bot: Bot) -> None:
    user = message.from_user
    if not user or user.id not in ADMIN_IDS:
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer(
            "Формат: <code>/broadcast Текст важливої новини для всіх підписників</code>",
            parse_mode="HTML",
        )
        return
    body = parts[1].strip()
    sent, total = await broadcast_custom_news(
        bot=bot,
        title="⚡️ Важливе оновлення від Адміна",
        text=body,
        save_to_feed=True,
    )
    await message.answer(
        f"✅ Повідомлення надіслано <b>{sent}</b> з <b>{total}</b> отримувачів (підписникам + адмінам) та додано у стрічку Mini App.",
        parse_mode="HTML",
    )


@router.message(Command("refund"))
async def cmd_refund(message: Message, bot: Bot) -> None:
    user = message.from_user
    if not user or user.id not in ADMIN_IDS:
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) > 1:
        arg = parts[1].strip()
        if not arg.isdigit():
            await message.answer("Формат: <code>/refund USER_ID</code> (або просто <code>/refund</code> для себе).", parse_mode="HTML")
            return
        target_uid = int(arg)
    else:
        target_uid = user.id

    last = get_last_star_payment(target_uid)
    if not last:
        await message.answer(f"У користувача <code>{target_uid}</code> немає оплат у ⭐️ для повернення.", parse_mode="HTML")
        return
    try:
        refund_uid = int(last["user_id"])
        await bot.refund_star_payment(
            user_id=refund_uid,
            telegram_payment_charge_id=last["telegram_payment_charge_id"],
        )
        delete_purchase_by_id(last["id"])
        await message.answer(
            f"💸 <b>Успішно повернено {last['stars_paid']} ⭐️</b> користувачу <code>{refund_uid}</code>!\n"
            f"Доступ до <code>{last['product_id']}</code> скасовано.",
            parse_mode="HTML",
        )
    except Exception as e:
        await message.answer(f"Помилка повернення: {e}")


@router.message(Command("gencode"))
async def cmd_gencode(message: Message) -> None:
    user = message.from_user
    if not user or user.id not in ALL_STAFF_IDS:
        return

    parts = (message.text or "").split(maxsplit=4)
    if len(parts) < 4:
        await message.answer(
            "Формат: <code>/gencode USER_ID PRODUCT_ID PRICE_STARS [коментар]</code>",
            parse_mode="HTML",
        )
        return

    try:
        target_uid = int(parts[1])
        product_id = parts[2].strip()
        price_stars = int(parts[3])
        note = parts[4].strip() if len(parts) > 4 else ""
    except ValueError:
        await message.answer("Помилка: USER_ID та PRICE_STARS мають бути числами.")
        return

    if product_id not in PRODUCT_TITLES:
        await message.answer(
            "Невідомий PRODUCT_ID. Доступні: <code>course_basic</code>, <code>course_pro</code>, <code>sub_news_30d</code>",
            parse_mode="HTML",
        )
        return

    code = create_promo_code(
        product_id=product_id,
        target_user_id=target_uid,
        custom_price_stars=price_stars,
        created_by=user.id,
        note=note,
    )
    price_desc = "0 ⭐️ (безкоштовно після подарунка)" if price_stars == 0 else f"{price_stars} ⭐️ (спец-ціна)"
    await message.answer(
        "✅ <b>Персональний код створено!</b>\n\n"
        f"🔑 Код: <code>{code}</code>\n"
        f"👤 Для Telegram ID: <code>{target_uid}</code>\n"
        f"📦 Продукт: <b>{PRODUCT_TITLES[product_id][0]}</b>\n"
        f"💰 Ціна активації: <b>{price_desc}</b>\n\n"
        "<i>Цей код спрацює ТІЛЬКИ на акаунті з вказаним ID і згорить після одного використання.</i>",
        parse_mode="HTML",
    )


@router.message(Command("sendnews"))
async def cmd_sendnews(message: Message, bot: Bot) -> None:
    user = message.from_user
    if not user or user.id not in ADMIN_IDS:
        return
    await message.answer("⏳ Збираю новини з відкритих джерел та фільтрую шум...")
    sent_count, digest = await broadcast_daily_news(bot)
    await message.answer(
        f"✅ Дайджест <b>{digest['title']}</b> сформовано і надіслано <b>{sent_count}</b> підписникам.",
        parse_mode="HTML",
    )


async def create_stars_invoice_link(
    bot: Bot,
    user_id: int,
    product_id: str,
    price_stars: int,
    promo_code: str | None = None,
) -> str:
    title, description, _ = PRODUCT_TITLES[product_id]
    if promo_code:
        title = f"{title} (Спец-ціна)"
    payload = json.dumps(
        {
            "uid": user_id,
            "pid": product_id,
            "code": promo_code,
        },
        separators=(",", ":"),
    )
    return await bot.create_invoice_link(
        title=title[:32],
        description=description[:255],
        payload=payload,
        provider_token="",  # Пусто для цифровых товаров за Telegram Stars (XTR)
        currency="XTR",
        prices=[LabeledPrice(label="Telegram Stars", amount=price_stars)],
    )


@router.pre_checkout_query()
async def on_pre_checkout(query: PreCheckoutQuery) -> None:
    try:
        if query.currency != "XTR":
            await query.answer(ok=False, error_message="Підтримується лише оплата Telegram Stars.")
            return

        data = json.loads(query.invoice_payload)
        uid = int(data.get("uid", 0))
        pid = data.get("pid", "")
        code = data.get("code")

        if uid != query.from_user.id or pid not in PRODUCT_TITLES:
            await query.answer(ok=False, error_message="Некоректні дані замовлення.")
            return

        if pid == "test_1_star" and query.from_user.id not in ADMIN_IDS:
            await query.answer(ok=False, error_message="Недостатньо прав для тестового платежу.")
            return

        expected_price = PRODUCT_TITLES[pid][2]
        if code:
            ok, err, promo = validate_promo_code(code, query.from_user.id)
            if not ok or not promo:
                await query.answer(ok=False, error_message=err)
                return
            if promo["product_id"] != pid:
                await query.answer(ok=False, error_message="Код не відповідає обраному продукту.")
                return
            expected_price = int(promo["custom_price_stars"])

        if int(query.total_amount) != int(expected_price):
            await query.answer(ok=False, error_message="Сума оплати не відповідає ціні на сервері.")
            return

        await query.answer(ok=True)
    except Exception:
        await query.answer(ok=False, error_message="Помилка перевірки замовлення.")


@router.message(F.successful_payment)
async def on_successful_payment(message: Message) -> None:
    payment = message.successful_payment
    if not payment or not message.from_user:
        return

    user_id = message.from_user.id
    upsert_user(user_id, message.from_user.username or "", message.from_user.first_name or "")

    try:
        data = json.loads(payment.invoice_payload)
        pid = data["pid"]
        code = data.get("code")
    except Exception:
        pid = "course_basic"
        code = None

    source = "gift_code" if code else "stars"
    if code:
        mark_promo_code_used(code, user_id)

    charge_id = payment.telegram_payment_charge_id or ""
    expires_at = grant_product(
        user_id=user_id,
        product_id=pid,
        stars_paid=payment.total_amount,
        source=source,
        code_used=code,
        charge_id=charge_id,
    )

    if pid == "test_1_star":
        await message.answer(
            f"🧪 <b>Тестова оплата ({payment.total_amount} ⭐️) пройшла успішно!</b>\n\n"
            "Натисніть /refund, щоб Telegram миттєво повернув цю зірку назад вам на баланс.",
            parse_mode="HTML",
        )
        return

    prod_name = PRODUCT_TITLES.get(pid, (pid,))[0]
    extra = (
        f"\n📅 Підписка активна до: <code>{expires_at[:10]}</code>"
        if expires_at
        else "\n♾ Доступ відкрито назавжди!"
    )
    await message.answer(
        f"🎉 <b>Оплата успішна ({payment.total_amount} ⭐️)!</b>\n\n"
        f"Вам відкрито: <b>{prod_name}</b>{extra}\n"
        "Відкрийте Mini App, щоб розпочати перегляд.",
        reply_markup=_webapp_keyboard(),
        parse_mode="HTML",
    )


async def _safe_send_call(coro_factory) -> bool:
    """Выполняет отправку в Telegram с обработкой 429 RetryAfter."""
    for attempt in range(3):
        try:
            await coro_factory()
            return True
        except TelegramRetryAfter as e:
            wait_sec = float(e.retry_after) + 0.5
            logger.warning(f"Telegram rate limit (429): ждем {wait_sec}s...")
            await asyncio.sleep(wait_sec)
        except TelegramForbiddenError:
            return False
        except Exception as e:
            logger.warning(f"Ошибка отправки сообщения: {e}")
            return False
    return False


async def _broadcast_batched(
    bot: Bot,
    recipients: list[int],
    text: str,
    photo_path: str = "",
    photo_caption: str = "",
) -> int:
    """
    Отправляет сообщения группами с соблюдением лимита Telegram (~30 сообщ./сек):
    не более 25 сообщений в одном батче + пауза 1.1 сек между группами.
    """
    kb = _webapp_keyboard()
    has_chart = bool(photo_path and Path(photo_path).exists())
    sent_users = 0
    msgs_in_batch = 0
    BATCH_LIMIT = 25

    for uid in recipients:
        ok = await _safe_send_call(
            lambda u=uid: bot.send_message(
                chat_id=u,
                text=text[:4000],
                parse_mode="HTML",
                reply_markup=None if has_chart else kb,
                disable_web_page_preview=True,
            )
        )
        if ok:
            msgs_in_batch += 1
            if has_chart:
                await asyncio.sleep(0.04)
                await _safe_send_call(
                    lambda u=uid: bot.send_photo(
                        chat_id=u,
                        photo=FSInputFile(photo_path),
                        caption=photo_caption,
                        reply_markup=kb,
                    )
                )
                msgs_in_batch += 1
            sent_users += 1

        # Пауза между группами по ~25 сообщений, чтобы не упереться в лимит 30/сек
        if msgs_in_batch >= BATCH_LIMIT:
            await asyncio.sleep(1.1)
            msgs_in_batch = 0
        else:
            await asyncio.sleep(0.04)

    return sent_users


async def broadcast_daily_news(bot: Bot | None) -> tuple[int, dict[str, Any]]:
    digest = await generate_daily_digest()
    if not bot:
        return 0, digest

    subscribers = get_active_news_subscribers()
    recipients = list(dict.fromkeys([*subscribers, *ADMIN_IDS]))
    sent = await _broadcast_batched(
        bot=bot,
        recipients=recipients,
        text=digest["summary_text"],
        photo_path=digest.get("chart_path") or "",
        photo_caption="📊 Теплова карта ринку (Heatmap) та графіки цін за 7 днів",
    )

    update_digest_sent_count(digest["digest_date"], sent)
    return sent, digest


async def broadcast_custom_news(
    bot: Bot | None,
    title: str,
    text: str,
    save_to_feed: bool = True,
) -> tuple[int, int]:
    """Отправляет ручное срочное сообщение от админа всем активным подписчикам на новости."""
    clean_title = (title or "⚡️ Важливе оновлення").strip()
    clean_text = text.strip()
    full_msg = f"<b>{clean_title}</b>\n\n{clean_text}"

    if save_to_feed:
        digest_key = save_manual_news_alert(clean_title, clean_text)
    else:
        digest_key = None

    subscribers = get_active_news_subscribers()
    recipients = list(dict.fromkeys([*subscribers, *ADMIN_IDS]))
    if not bot:
        return 0, len(recipients)

    sent = await _broadcast_batched(
        bot=bot,
        recipients=recipients,
        text=full_msg,
    )

    if digest_key:
        update_digest_sent_count(digest_key, sent)
    return sent, len(recipients)


async def configure_bot_menu_button(bot: Bot | None) -> None:
    """Устанавливает кнопку MenuButtonWebApp внизу чата для мгновенного открытия Mini App без /start."""
    if not bot or not WEBAPP_URL.startswith("https://"):
        return
    try:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(
                text="🚀 Академія",
                web_app=WebAppInfo(url=WEBAPP_URL),
            )
        )
        logger.info(f"MenuButtonWebApp установлен на {WEBAPP_URL}")
    except Exception as e:
        logger.warning(f"Не удалось установить MenuButtonWebApp: {e}")


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(router)
    return dp
