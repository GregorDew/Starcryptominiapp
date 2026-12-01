# ⭐️ StarCrypto Academy & News Radar (Telegram Mini App)

Закрита освітня платформа з криптовалют та щоденний радар фундаментальних новин у **Telegram Mini App** з оплатою через **Telegram Stars (`XTR`)** та персональними подарунковими спец-кодами.

---

## 🚀 Основні можливості

* **Захищений плеєр презентацій (телефон + ПК):**
  * **Базовий курс (`250 ⭐️`):** 22 слайди + 22 розділи.
  * **Продвинутий PRO-курс (`2000 ⭐️`):** 204 слайди + 64 уроки (10 модулів).
  * Захист від копіювання та скачування: слайди рендеряться по одному через HTML5 `<canvas>` з вшитим водяним знаком (`@username • ID`), без прямих посилань на файли.
  * Масштабований каталог із резервом під майбутні курси та листом очікування.
* **Щоденний «Крипто-Радар Новин» (`1000 ⭐️ / міс`):**
  * Автоматична розсилка щодня о **12:00 за Києвом** (з батчингом по 25 повідомлень для дотримання лімітів Telegram Bot API).
  * Збір новин із відкритих першоджерел (**The Block, DL News, Blockworks, CryptoSlate, CoinDesk, Cointelegraph, Decrypt, Bitcoin Magazine, ForexFactory USD High, DefiLlama, CoinGecko**).
  * Нейтральний переклад та упаковка через **Groq / Gemini API** без прогнозів «вище/нижче».
  * Генерація зображення **Market Heatmap + 7-денні графіки (BTC, ETH, SOL, TON)** у кожному випуску.
* **Ручні термінові сповіщення від Адміна:**
  * Можливість миттєво розіслати важливу новину всім активним підписникам через панель у Mini App або команду `/broadcast`.
* **Оплата подарунком та допомога модератора:**
  * Кнопка зв'язку з модератором + генерація одноразових спец-кодів (`GIFT-XXXX-XXXX`), жорстко прив'язаних до `Telegram ID` покупця, із підтримкою повної (`0 ⭐️`) або зниженої ціни.
* **Безпека оплати:**
  * Ціни беруться виключно на бекенді; подвійна перевірка суми та валюти `XTR` у `pre_checkout_query`.

---

## 📁 Структура проєкту

```text
miniappstarcrypto/
├── main.py                 # Єдина точка запуску: FastAPI + Aiogram + APScheduler (12:00 Kyiv)
├── bot.py                  # Telegram-бот, оплата Stars (XTR), команди адміна/модератора, батч-розсилка
├── server.py               # FastAPI-сервер Mini App, валідація initData, захищена видача слайдів
├── database.py             # SQLite БД (користувачі, покупки, іменні спец-коди, новини, прогрес)
├── news_engine.py          # Парсер і фільтр новин + нейтральна упаковка через Groq/Gemini
├── market_visuals.py       # Генератор теплової карти ринку (Heatmap) та 7-денних графіків цін
├── extract_courses.py      # Розпакування .pptx та .md у data/courses_storage/
├── config.py               # Конфігурація з .env
├── run_app.bat             # Швидкий запуск на Windows
├── webapp/                 # Інтерфейс Mini App (HTML / CSS / JS)
└── tests/                  # Автотести Pytest
```

---

## ⚙️ Налаштування (`.env`)

Скопіюй `.env.example` у `.env` та заповни параметри:

```env
BOT_TOKEN=токен_від_BotFather
WEBAPP_URL=https://твій_публічний_https_адрес
ADMIN_IDS=твій_telegram_id
MODERATOR_IDS=id_модератора
MODERATOR_USERNAME=username_модератора_без_@

PRICE_BASIC_COURSE=250
PRICE_PRO_COURSE=2000
PRICE_NEWS_MONTHLY=1000

TIMEZONE=Europe/Kyiv
NEWS_SEND_HOUR=12
NEWS_SEND_MINUTE=0

GROQ_API_KEY=безкоштовний_ключ_groq
```

---

## ▶️ Запуск на Windows (ПК + Cloudflare Tunnel)

1. Встанови залежності:
   ```powershell
   pip install -r requirements.txt
   ```
2. Розпакуй презентації (якщо ще не розпаковані або додані нові курси):
   ```powershell
   python extract_courses.py
   ```
3. Запусти публічний HTTPS-тунель:
   ```powershell
   cloudflared tunnel --url http://localhost:8000
   ```
   Встав видану `https://...` адресу в `WEBAPP_URL=` у файлі `.env`.
4. Запусти бота та сервер:
   ```powershell
   python main.py
   ```
   *(або подвійним кліком по `run_app.bat`)*.

---

## 🤖 Команди персоналу в Telegram-боті

* `/start` — привітання та кнопка відкриття Mini App (також внизу чату автоматично встановлюється `MenuButtonWebApp`).
* `/myid` — дізнатися свій цифровий Telegram ID.
* `/mod` або `/admin` — статистика та довідка по командах.
* `/gencode USER_ID PRODUCT_ID PRICE_STARS [коментар]` — створити персональний одноразовий код.
* `/broadcast Текст` — терміново надіслати свою новину всім підписникам новин.
* `/sendnews` — зібрати й розіслати авто-дайджест новин прямо зараз.
* `/refund [USER_ID]` — повернути останній платіж у ⭐️ (тільки для `ADMIN_IDS`).

---

## 🧪 Тестування

```powershell
python -m pytest -v
```
