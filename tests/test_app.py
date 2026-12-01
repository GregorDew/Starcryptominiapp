import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import bot as bot_module
import config
import database
import server


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    """Изолирует БД и роли для каждого теста, не затрагивая боевую data/app.db."""
    test_db = tmp_path / "test_app.db"
    monkeypatch.setattr(database, "DB_PATH", test_db)
    monkeypatch.setattr(config, "DB_PATH", test_db)
    monkeypatch.setattr(config, "ADMIN_IDS", {10001})
    monkeypatch.setattr(config, "MODERATOR_IDS", {20001})
    monkeypatch.setattr(config, "ALL_STAFF_IDS", {10001, 20001})
    monkeypatch.setattr(server, "ADMIN_IDS", {10001})
    monkeypatch.setattr(server, "ALL_STAFF_IDS", {10001, 20001})
    monkeypatch.setattr(bot_module, "ADMIN_IDS", {10001})
    monkeypatch.setattr(bot_module, "ALL_STAFF_IDS", {10001, 20001})
    monkeypatch.setattr(config, "PRICE_BASIC_COURSE", 250)
    patched_titles = {
        **bot_module.PRODUCT_TITLES,
        "course_basic": (
            bot_module.PRODUCT_TITLES["course_basic"][0],
            bot_module.PRODUCT_TITLES["course_basic"][1],
            250,
        ),
    }
    monkeypatch.setattr(bot_module, "PRODUCT_TITLES", patched_titles)
    monkeypatch.setattr(server, "PRODUCT_TITLES", patched_titles)
    monkeypatch.setattr(config, "DEV_MODE", True)
    monkeypatch.setattr(server, "DEV_MODE", True)

    database.init_db()

    fake_bot = SimpleNamespace(
        create_invoice_link=AsyncMock(return_value="https://t.me/$fake_invoice"),
        send_message=AsyncMock(),
        send_photo=AsyncMock(),
        refund_star_payment=AsyncMock(),
    )
    server.set_bot_instance(fake_bot)
    yield fake_bot
    server.set_bot_instance(None)


def _as_user(monkeypatch, uid: int) -> TestClient:
    monkeypatch.setattr(config, "DEV_USER_ID", uid)
    monkeypatch.setattr(server, "DEV_USER_ID", uid)
    return TestClient(server.app)


def test_backend_enforces_real_prices_ignoring_frontend_payload(isolated_env, monkeypatch):
    """Нельзя купить курс за 1 звезду с фронтенда — цена всегда берется с бэкенда."""
    fake_bot = isolated_env
    client = _as_user(monkeypatch, 50001)

    # Пытаемся подсунуть price_stars=1 в JSON
    r = client.post(
        "/api/invoice",
        json={"product_id": "course_basic", "price_stars": 1, "amount": 1},
    )
    assert r.status_code == 200
    assert r.json()["price_stars"] == config.PRICE_BASIC_COURSE
    assert fake_bot.create_invoice_link.await_args.kwargs["prices"][0].amount == config.PRICE_BASIC_COURSE

    # Продвинутый курс — строго 2000 ⭐️
    r2 = client.post("/api/invoice", json={"product_id": "course_pro", "price_stars": 1})
    assert r2.status_code == 200
    assert r2.json()["price_stars"] == config.PRICE_PRO_COURSE

    # Подписка на новости — строго 1000 ⭐️
    r3 = client.post("/api/invoice", json={"product_id": "sub_news_30d", "price_stars": 1})
    assert r3.status_code == 200
    assert r3.json()["price_stars"] == config.PRICE_NEWS_MONTHLY


def test_regular_user_cannot_create_1_star_test_invoice(isolated_env, monkeypatch):
    """Обычный пользователь не может вызвать test_1_star ни через /api/invoice, ни через /api/admin/test_invoice."""
    client = _as_user(monkeypatch, 50001)

    r1 = client.post("/api/invoice", json={"product_id": "test_1_star"})
    assert r1.status_code == 400

    r2 = client.post("/api/admin/test_invoice")
    assert r2.status_code == 403

    # А админ может
    admin_client = _as_user(monkeypatch, 10001)
    r3 = admin_client.post("/api/admin/test_invoice")
    assert r3.status_code == 200
    assert r3.json()["price_stars"] == 1


def test_pre_checkout_rejects_tampered_amount_and_currency(isolated_env):
    """pre_checkout_query отклоняет подмену суммы или валюты."""
    async def _run():
        query_bad_amount = SimpleNamespace(
            currency="XTR",
            total_amount=1,
            from_user=SimpleNamespace(id=50001),
            invoice_payload=json.dumps({"uid": 50001, "pid": "course_basic", "code": None}),
            answer=AsyncMock(),
        )
        await bot_module.on_pre_checkout(query_bad_amount)
        query_bad_amount.answer.assert_awaited_once()
        assert query_bad_amount.answer.await_args.kwargs["ok"] is False

        query_bad_currency = SimpleNamespace(
            currency="USD",
            total_amount=config.PRICE_BASIC_COURSE,
            from_user=SimpleNamespace(id=50001),
            invoice_payload=json.dumps({"uid": 50001, "pid": "course_basic", "code": None}),
            answer=AsyncMock(),
        )
        await bot_module.on_pre_checkout(query_bad_currency)
        assert query_bad_currency.answer.await_args.kwargs["ok"] is False

        query_ok = SimpleNamespace(
            currency="XTR",
            total_amount=config.PRICE_BASIC_COURSE,
            from_user=SimpleNamespace(id=50001),
            invoice_payload=json.dumps({"uid": 50001, "pid": "course_basic", "code": None}),
            answer=AsyncMock(),
        )
        await bot_module.on_pre_checkout(query_ok)
        assert query_ok.answer.await_args.kwargs["ok"] is True

    asyncio.run(_run())


def test_course_access_locked_even_for_admin_until_purchased(isolated_env, monkeypatch):
    """По умолчанию и курсы, и новости закрыты даже для админа, пока не куплены."""
    admin_client = _as_user(monkeypatch, 10001)

    boot = admin_client.get("/api/bootstrap").json()
    basic = next(c for c in boot["courses"] if c["id"] == "course_basic")
    assert basic["purchased"] is False
    assert boot["news_subscription"]["active"] is False

    # Демо слайд 1 открыт, слайд 5 закрыт (403), новости закрыты (403)
    assert admin_client.get("/api/course/course_basic/slide/1").status_code == 200
    assert admin_client.get("/api/course/course_basic/slide/5").status_code == 403
    assert admin_client.get("/api/news").status_code == 403


def test_moderator_gift_code_binding_and_one_time_use(isolated_env, monkeypatch):
    """Персональный спец-код привязан к ID покупателя, одноразовый и может снижать цену."""
    mod_client = _as_user(monkeypatch, 20001)
    r_code = mod_client.post(
        "/api/staff/create_code",
        json={
            "target_user_id": 50001,
            "product_id": "course_basic",
            "custom_price_stars": 0,
            "note": "Подарунок",
        },
    )
    assert r_code.status_code == 200
    code = r_code.json()["code"]

    # Чужой аккаунт не может активировать код
    other_client = _as_user(monkeypatch, 50002)
    r_fail = other_client.post("/api/redeem_code", json={"code": code})
    assert r_fail.status_code == 400

    # Владелец активирует бесплатно -> открывается доступ -> повторно код не работает
    owner_client = _as_user(monkeypatch, 50001)
    r_ok = owner_client.post("/api/redeem_code", json={"code": code})
    assert r_ok.status_code == 200
    assert r_ok.json()["status"] == "unlocked"
    assert owner_client.get("/api/course/course_basic/slide/5").status_code == 200
    assert owner_client.post("/api/redeem_code", json={"code": code}).status_code == 400


def test_admin_broadcast_news_and_permissions(isolated_env, monkeypatch):
    """Только админ может рассылать важные новости подписчикам, модератор получает 403."""
    # Подписчик 50001 купил новости
    database.grant_product(50001, "sub_news_30d", stars_paid=1000, source="stars")

    mod_client = _as_user(monkeypatch, 20001)
    assert mod_client.post("/api/admin/broadcast_news", json={"text": "Test"}).status_code == 403

    admin_client = _as_user(monkeypatch, 10001)
    r = admin_client.post(
        "/api/admin/broadcast_news",
        json={"title": "⚡️ Важливо", "text": "ФРС знизила ставку", "save_to_feed": True},
    )
    assert r.status_code == 200
    assert r.json()["sent_count"] == 2  # 50001 + 10001 (admin)

    # Проверяем, что новость сохранилась в ленту подписчика
    sub_client = _as_user(monkeypatch, 50001)
    news_res = sub_client.get("/api/news")
    assert news_res.status_code == 200
    assert any("ФРС знизила ставку" in d["summary_text"] for d in news_res.json()["digests"])


def test_batched_broadcast_handles_large_audience_and_blocks(isolated_env, monkeypatch):
    """Массовая рассылка батчами отправляет всем, не падая при блокировке бота одним юзером."""
    fake_bot = isolated_env
    # Ускоряем sleep для теста
    monkeypatch.setattr(bot_module.asyncio, "sleep", AsyncMock())

    async def fake_send_message(chat_id, **kwargs):
        if chat_id == 10:
            raise bot_module.TelegramForbiddenError(method="sendMessage", message="Forbidden")

    fake_bot.send_message = AsyncMock(side_effect=fake_send_message)
    recipients = list(range(1, 61))  # 60 получателей (> 2 батча по 25)
    sent = asyncio.run(bot_module._broadcast_batched(fake_bot, recipients, "Новини дня"))
    assert sent == 59
    assert fake_bot.send_message.await_count == 60
