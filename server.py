import base64
import hashlib
import hmac
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from bot import PRODUCT_TITLES, broadcast_custom_news, broadcast_daily_news, create_stars_invoice_link
from config import (
    ADMIN_IDS,
    ALL_STAFF_IDS,
    BOT_TOKEN,
    COURSES_STORAGE_DIR,
    DEV_MODE,
    DEV_USER_ID,
    MODERATOR_USERNAME,
    PRICE_BASIC_COURSE,
    PRICE_NEWS_MONTHLY,
    PRICE_PRO_COURSE,
    WEBAPP_DIR,
    get_user_role,
)
from database import (
    clear_user_purchases,
    create_promo_code,
    delete_purchase_by_id,
    get_admin_stats,
    get_last_star_payment,
    get_latest_news_digests,
    get_news_subscription_status,
    get_slide_progress,
    get_user_purchased_courses,
    get_user_waitlist,
    grant_product,
    has_course_access,
    list_promo_codes,
    mark_promo_code_used,
    save_slide_progress,
    toggle_waitlist,
    upsert_user,
    validate_promo_code,
)

app = FastAPI(title="StarCrypto Academy & News Radar")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Ссылка на запущенного Telegram-бота (устанавливается из main.py)
BOT_INSTANCE: Any = None


def set_bot_instance(bot: Any) -> None:
    global BOT_INSTANCE
    BOT_INSTANCE = bot


def _verify_telegram_init_data(init_data: str) -> dict[str, Any]:
    if not init_data:
        if DEV_MODE:
            return {
                "id": DEV_USER_ID,
                "username": "dev_admin",
                "first_name": "Developer",
            }
        raise HTTPException(status_code=401, detail="Отсутствует авторизация Telegram WebApp")

    parsed = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = parsed.pop("hash", None)
    if not received_hash:
        raise HTTPException(status_code=401, detail="Некорректный initData")

    if not BOT_TOKEN or "EXAMPLE_TOKEN" in BOT_TOKEN:
        if DEV_MODE:
            user_json = parsed.get("user", "{}")
            return json.loads(user_json) if user_json else {"id": DEV_USER_ID, "username": "dev", "first_name": "Dev"}
        raise HTTPException(status_code=500, detail="BOT_TOKEN не настроен")

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
    calculated_hash = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(calculated_hash, received_hash):
        raise HTTPException(status_code=401, detail="Подпись Telegram недействительна")

    user_raw = parsed.get("user")
    if not user_raw:
        raise HTTPException(status_code=401, detail="Нет данных пользователя")
    return json.loads(user_raw)


def get_current_user(
    x_telegram_init_data: str = Header(default="", alias="X-Telegram-Init-Data"),
) -> dict[str, Any]:
    user = _verify_telegram_init_data(x_telegram_init_data)
    uid = int(user["id"])
    upsert_user(uid, user.get("username", ""), user.get("first_name", ""))
    return {
        "id": uid,
        "username": user.get("username", ""),
        "first_name": user.get("first_name", "Гість"),
        "role": get_user_role(uid),
    }


def _load_manifest() -> list[dict[str, Any]]:
    manifest_path = COURSES_STORAGE_DIR / "courses_manifest.json"
    if not manifest_path.exists():
        return []
    items = json.loads(manifest_path.read_text(encoding="utf-8"))
    # Подставляем актуальные цены из .env
    for item in items:
        if item["id"] == "course_basic":
            item["price_stars"] = PRICE_BASIC_COURSE
        elif item["id"] == "course_pro":
            item["price_stars"] = PRICE_PRO_COURSE
    return items


def _load_course_data(course_id: str) -> dict[str, Any]:
    course_file = COURSES_STORAGE_DIR / course_id / "course_data.json"
    if not course_file.exists():
        raise HTTPException(status_code=404, detail="Курс не найден")
    return json.loads(course_file.read_text(encoding="utf-8"))


# === Модели запросов ===
class InvoiceRequest(BaseModel):
    product_id: str


class RedeemCodeRequest(BaseModel):
    code: str


class WaitlistRequest(BaseModel):
    course_id: str


class ModCreateCodeRequest(BaseModel):
    target_user_id: int
    product_id: str
    custom_price_stars: int = 0
    note: str = ""


class AdminGrantRequest(BaseModel):
    target_user_id: int
    product_id: str


class AdminBroadcastRequest(BaseModel):
    title: str = "⚡️ Важливе оновлення від Адміна"
    text: str
    save_to_feed: bool = True


# === Пользовательские эндпоинты ===
@app.get("/api/bootstrap")
def api_bootstrap(user: dict[str, Any] = Depends(get_current_user)):
    uid = user["id"]
    purchased = get_user_purchased_courses(uid)
    waitlist = get_user_waitlist(uid)
    news_sub = get_news_subscription_status(uid)

    courses = []
    for c in _load_manifest():
        cid = c["id"]
        is_purchased = cid in purchased
        courses.append(
            {
                **c,
                "purchased": is_purchased,
                "in_waitlist": cid in waitlist,
                "progress_slide": get_slide_progress(uid, cid) if is_purchased else 1,
            }
        )

    return {
        "user": user,
        "moderator_username": MODERATOR_USERNAME,
        "news_subscription": {
            **news_sub,
            "price_stars": PRICE_NEWS_MONTHLY,
            "send_time_kyiv": "12:00",
        },
        "courses": courses,
    }


@app.get("/api/course/{course_id}/toc")
def api_course_toc(course_id: str, user: dict[str, Any] = Depends(get_current_user)):
    uid = user["id"]
    data = _load_course_data(course_id)
    has_access = has_course_access(uid, course_id)
    demo_limit = int(data.get("demo_slides", 2))

    toc = []
    for s in data["slides"]:
        s_num = int(s["slide_num"])
        toc.append(
            {
                "slide_num": s_num,
                "module": s["module"],
                "lesson_title": s["lesson_title"],
                "locked": not has_access and s_num > demo_limit,
            }
        )

    return {
        "course_id": course_id,
        "title": data["title"],
        "has_access": has_access,
        "demo_slides": demo_limit,
        "total_slides": data["total_slides"],
        "last_slide_num": get_slide_progress(uid, course_id),
        "toc": toc,
    }


@app.get("/api/course/{course_id}/slide/{slide_num}")
def api_course_slide(
    course_id: str,
    slide_num: int,
    user: dict[str, Any] = Depends(get_current_user),
):
    uid = user["id"]
    data = _load_course_data(course_id)
    has_access = has_course_access(uid, course_id)
    demo_limit = int(data.get("demo_slides", 2))

    if slide_num < 1 or slide_num > len(data["slides"]):
        raise HTTPException(status_code=404, detail="Слайд не найден")

    if not has_access and slide_num > demo_limit:
        raise HTTPException(
            status_code=403,
            detail="Цей слайд доступний після придбання курсу.",
        )

    slide = data["slides"][slide_num - 1]
    img_path = COURSES_STORAGE_DIR / course_id / "slides" / slide["image"]
    if not img_path.exists():
        raise HTTPException(status_code=404, detail="Файл слайда не найден")

    ext = img_path.suffix.lower().lstrip(".") or "png"
    b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
    image_data_url = f"data:image/{ext};base64,{b64}"

    if has_access:
        save_slide_progress(uid, course_id, slide_num)

    return {
        "course_id": course_id,
        "slide_num": slide_num,
        "total_slides": data["total_slides"],
        "has_access": has_access,
        "module": slide["module"],
        "lesson_title": slide["lesson_title"],
        "lesson_content": slide["lesson_content"],
        "image_data_url": image_data_url,
    }


@app.post("/api/invoice")
async def api_create_invoice(
    req: InvoiceRequest,
    user: dict[str, Any] = Depends(get_current_user),
):
    if req.product_id == "test_1_star" or req.product_id not in PRODUCT_TITLES:
        raise HTTPException(status_code=400, detail="Неизвестный продукт")
    if not BOT_INSTANCE:
        raise HTTPException(
            status_code=503,
            detail="Telegram-бот не подключен (проверьте BOT_TOKEN в .env).",
        )

    # Цена берется ИСКЛЮЧИТЕЛЬНО с бэкенда, любые поля цены с клиента игнорируются
    _, _, price = PRODUCT_TITLES[req.product_id]
    url = await create_stars_invoice_link(
        bot=BOT_INSTANCE,
        user_id=user["id"],
        product_id=req.product_id,
        price_stars=price,
        promo_code=None,
    )
    return {"invoice_url": url, "price_stars": price}


@app.post("/api/redeem_code")
async def api_redeem_code(
    req: RedeemCodeRequest,
    user: dict[str, Any] = Depends(get_current_user),
):
    uid = user["id"]
    ok, msg, promo = validate_promo_code(req.code, uid)
    if not ok or not promo:
        raise HTTPException(status_code=400, detail=msg)

    product_id = promo["product_id"]
    custom_price = int(promo["custom_price_stars"])
    code_clean = promo["code"]

    if custom_price == 0:
        marked = mark_promo_code_used(code_clean, uid)
        if not marked:
            raise HTTPException(status_code=400, detail="Код уже использован.")
        expires_at = grant_product(
            user_id=uid,
            product_id=product_id,
            stars_paid=0,
            source="gift_code",
            code_used=code_clean,
        )
        return {
            "status": "unlocked",
            "product_id": product_id,
            "expires_at": expires_at,
            "message": "Персональний код активовано! Доступ відкрито.",
        }

    # Если цена > 0 ⭐️ (скидка после подарка) — выставляем счет со спец-ценой
    if not BOT_INSTANCE:
        raise HTTPException(
            status_code=503,
            detail="Telegram-бот не підключений для виставлення рахунку зі знижкою.",
        )

    invoice_url = await create_stars_invoice_link(
        bot=BOT_INSTANCE,
        user_id=uid,
        product_id=product_id,
        price_stars=custom_price,
        promo_code=code_clean,
    )
    return {
        "status": "invoice",
        "product_id": product_id,
        "price_stars": custom_price,
        "invoice_url": invoice_url,
        "message": f"Код прийнято! Ваша спец-ціна: {custom_price} ⭐️",
    }


@app.post("/api/waitlist")
def api_waitlist(
    req: WaitlistRequest,
    user: dict[str, Any] = Depends(get_current_user),
):
    added = toggle_waitlist(user["id"], req.course_id)
    return {"in_waitlist": added}


@app.get("/api/news")
def api_news(user: dict[str, Any] = Depends(get_current_user)):
    uid = user["id"]
    sub = get_news_subscription_status(uid)
    if not sub["active"]:
        raise HTTPException(
            status_code=403,
            detail="Необхідна активна підписка на Крипто-Радар (1000 ⭐️/міс).",
        )
    raw_digests = get_latest_news_digests(limit=14)
    digests = []
    for d in raw_digests:
        chart_data_url = ""
        cpath = d.get("chart_path") or ""
        if cpath and Path(cpath).exists():
            b64 = base64.b64encode(Path(cpath).read_bytes()).decode("ascii")
            chart_data_url = f"data:image/png;base64,{b64}"
        digests.append({**d, "chart_data_url": chart_data_url})
    return {"subscription": sub, "digests": digests}


# === Панель Модератора и Админа ===
@app.get("/api/staff/overview")
def api_staff_overview(user: dict[str, Any] = Depends(get_current_user)):
    uid = user["id"]
    if uid not in ALL_STAFF_IDS:
        raise HTTPException(status_code=403, detail="Доступ только для модераторов и админа")
    return {
        "role": user["role"],
        "stats": get_admin_stats() if uid in ADMIN_IDS else None,
        "recent_codes": list_promo_codes(limit=30),
    }


@app.post("/api/staff/create_code")
def api_staff_create_code(
    req: ModCreateCodeRequest,
    user: dict[str, Any] = Depends(get_current_user),
):
    uid = user["id"]
    if uid not in ALL_STAFF_IDS:
        raise HTTPException(status_code=403, detail="Нет прав")
    if req.product_id not in PRODUCT_TITLES:
        raise HTTPException(status_code=400, detail="Неверный product_id")
    if req.custom_price_stars < 0:
        raise HTTPException(status_code=400, detail="Цена не может быть отрицательной")

    code = create_promo_code(
        product_id=req.product_id,
        target_user_id=req.target_user_id,
        custom_price_stars=req.custom_price_stars,
        created_by=uid,
        note=req.note,
    )
    return {"code": code, "target_user_id": req.target_user_id, "price_stars": req.custom_price_stars}


@app.post("/api/admin/grant")
def api_admin_grant(
    req: AdminGrantRequest,
    user: dict[str, Any] = Depends(get_current_user),
):
    if user["id"] not in ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Только для администратора")
    if req.product_id not in PRODUCT_TITLES:
        raise HTTPException(status_code=400, detail="Неверный product_id")
    exp = grant_product(req.target_user_id, req.product_id, stars_paid=0, source="admin_grant")
    return {"status": "granted", "expires_at": exp}


@app.post("/api/admin/trigger_news")
async def api_admin_trigger_news(user: dict[str, Any] = Depends(get_current_user)):
    if user["id"] not in ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Только для администратора")
    sent, digest = await broadcast_daily_news(BOT_INSTANCE)
    return {"sent_count": sent, "title": digest["title"]}


@app.post("/api/admin/refund_last")
async def api_admin_refund_last(user: dict[str, Any] = Depends(get_current_user)):
    uid = user["id"]
    if uid not in ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Только для администратора")
    if not BOT_INSTANCE:
        raise HTTPException(status_code=503, detail="Бот не подключен")
    last = get_last_star_payment(uid)
    if not last:
        raise HTTPException(status_code=404, detail="У вас нет тестовых платежей в ⭐️ для возврата.")
    try:
        await BOT_INSTANCE.refund_star_payment(
            user_id=uid,
            telegram_payment_charge_id=last["telegram_payment_charge_id"],
        )
        delete_purchase_by_id(last["id"])
        return {"refunded_stars": last["stars_paid"], "product_id": last["product_id"]}
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Ошибка возврата: {e}")


@app.post("/api/admin/grant_all_self")
def api_admin_grant_all_self(user: dict[str, Any] = Depends(get_current_user)):
    uid = user["id"]
    if uid not in ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Только для администратора")
    for pid in ("course_basic", "course_pro", "sub_news_30d"):
        grant_product(uid, pid, stars_paid=0, source="admin_grant")
    return {"status": "granted_all"}


@app.post("/api/admin/reset_my_purchases")
def api_admin_reset_my_purchases(user: dict[str, Any] = Depends(get_current_user)):
    uid = user["id"]
    if uid not in ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Только для администратора")
    clear_user_purchases(uid)
    return {"status": "reset"}


@app.post("/api/admin/test_invoice")
async def api_admin_test_invoice(user: dict[str, Any] = Depends(get_current_user)):
    if user["id"] not in ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Только для администратора")
    if not BOT_INSTANCE:
        raise HTTPException(status_code=503, detail="Бот не подключен")
    url = await create_stars_invoice_link(
        bot=BOT_INSTANCE,
        user_id=user["id"],
        product_id="test_1_star",
        price_stars=1,
        promo_code=None,
    )
    return {"invoice_url": url, "price_stars": 1}


@app.post("/api/admin/broadcast_news")
async def api_admin_broadcast_news(
    req: AdminBroadcastRequest,
    user: dict[str, Any] = Depends(get_current_user),
):
    if user["id"] not in ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Только для администратора")
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="Текст сообщения не может быть пустым")
    sent, total = await broadcast_custom_news(
        bot=BOT_INSTANCE,
        title=req.title,
        text=req.text,
        save_to_feed=req.save_to_feed,
    )
    return {"sent_count": sent, "total_recipients": total}


# === Раздача статики Mini App ===
if WEBAPP_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEBAPP_DIR)), name="static")


@app.get("/")
def serve_index():
    index_file = WEBAPP_DIR / "index.html"
    if not index_file.exists():
        return {"status": "Mini App frontend not found"}
    return FileResponse(str(index_file))
