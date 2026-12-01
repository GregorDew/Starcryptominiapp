"""
Ежедневный агрегатор и фильтр фундаментальных крипто-новостей и макро-событий.
Работает с бесплатными источниками без прогнозов «выше/ниже».
"""
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import feedparser
import httpx
import pytz
from bs4 import BeautifulSoup

from config import GEMINI_API_KEY, GROQ_API_KEY, TIMEZONE
from database import save_news_digest
from market_visuals import build_and_save_market_card

KYIV_TZ = pytz.timezone(TIMEZONE)

RSS_SOURCES = [
    ("The Block", "https://www.theblock.co/rss.xml"),
    ("DL News", "https://www.dlnews.com/arc/outboundfeeds/rss/"),
    ("Blockworks", "https://blockworks.co/feed"),
    ("CryptoSlate", "https://cryptoslate.com/feed/"),
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Cointelegraph", "https://cointelegraph.com/rss"),
    ("Decrypt", "https://decrypt.co/feed"),
    ("Bitcoin Magazine", "https://bitcoinmagazine.com/feed"),
]

NOISE_BLACKLIST = [
    "price prediction",
    "could reach",
    "could hit",
    "might soar",
    "set to explode",
    "analyst says",
    "analysts say",
    "opinion:",
    "sponsored",
    "press release",
    "giveaway",
    "best meme",
    "top 5",
    "top 3",
    "why xrp",
    "here's why",
    "millionaire",
]

FUNDAMENTAL_TRIGGERS: dict[str, tuple[int, str]] = {
    "etf": (5, "Інституційні фонди (ETF)"),
    "blackrock": (5, "Інституційні фонди"),
    "fidelity": (4, "Інституційні фонди"),
    "sec": (5, "Регуляція США (SEC)"),
    "cftc": (4, "Регуляція США"),
    "fomc": (6, "Ставка ФРС США"),
    "fed": (5, "Монетарна політика ФРС"),
    "powell": (5, "Заява голови ФРС"),
    "cpi": (6, "Інфляція США (CPI)"),
    "ppi": (5, "Інфляція виробників США (PPI)"),
    "inflation": (4, "Макроекономіка / Інфляція"),
    "interest rate": (5, "Процентна ставка"),
    "payroll": (5, "Ринок праці США (NFP)"),
    "unemployment": (5, "Безробіття США"),
    "binance": (4, "Топ-біржа (Binance)"),
    "coinbase": (4, "Топ-біржа (Coinbase)"),
    "upbit": (4, "Корейська біржа (Upbit)"),
    "listing": (4, "Лістинг активу"),
    "delisting": (4, "Делістинг активу"),
    "unlock": (4, "Розблок токенів"),
    "hack": (6, "Безпека / Злам"),
    "exploit": (6, "Вразливість / Експлойт"),
    "depeg": (6, "Депег стейблкоїна"),
    "tether": (4, "Ліквідність USDT"),
    "usdt": (3, "Ліквідність стейблкоїнів"),
    "usdc": (3, "Ліквідність стейблкоїнів"),
    "hardfork": (4, "Оновлення мережі"),
    "mainnet": (3, "Запуск мережі"),
    "regulation": (4, "Регуляція"),
    "mica": (4, "Регуляція ЄС (MiCA)"),
    "billion": (3, "Великий обсяг капіталу"),
    "treasury": (4, "Корпоративний/державний резерв"),
}

TICKER_PATTERNS = [
    "BTC", "ETH", "SOL", "TON", "BNB", "XRP", "ADA", "AVAX", "DOGE",
    "ARB", "OP", "SUI", "APT", "LINK", "UNI", "AAVE", "USDT", "USDC",
]


def _clean_html(raw: str) -> str:
    if not raw:
        return ""
    soup = BeautifulSoup(raw, "html.parser")
    return re.sub(r"\s+", " ", soup.get_text(" ")).strip()


def _detect_assets(text: str) -> list[str]:
    upper = text.upper()
    found = []
    if "BITCOIN" in upper or re.search(r"\bBTC\b", upper):
        found.append("BTC")
    if "ETHEREUM" in upper or re.search(r"\bETH\b", upper):
        found.append("ETH")
    if "SOLANA" in upper or re.search(r"\bSOL\b", upper):
        found.append("SOL")
    for t in TICKER_PATTERNS:
        if t not in found and re.search(rf"\b{t}\b", upper):
            found.append(t)
    return found[:5] if found else ["Весь ринок (BTC / Altcoins)"]


async def fetch_fear_greed(client: httpx.AsyncClient) -> dict[str, Any]:
    try:
        r = await client.get("https://api.alternative.me/fng/?limit=1", timeout=10)
        data = r.json()["data"][0]
        val = int(data["value"])
        label = data["value_classification"]
        ua_labels = {
            "Extreme Fear": "Екстремальний страх",
            "Fear": "Страх",
            "Neutral": "Нейтрально",
            "Greed": "Жадібність",
            "Extreme Greed": "Екстремальна жадібність",
        }
        return {"value": val, "label": ua_labels.get(label, label)}
    except Exception:
        return {"value": None, "label": "Немає даних"}


async def fetch_macro_calendar(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Берет макро-события США с Impact=High на сегодня и ближайшие 24 часа."""
    events: list[dict[str, Any]] = []
    try:
        r = await client.get(
            "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
            timeout=12,
        )
        raw_events = r.json()
        now_kyiv = datetime.now(KYIV_TZ)
        today_date = now_kyiv.date()
        tomorrow_date = today_date + timedelta(days=1)

        for ev in raw_events:
            if ev.get("country") != "USD":
                continue
            if ev.get("impact") != "High":
                continue
            date_str = ev.get("date")
            if not date_str:
                continue
            try:
                dt = datetime.fromisoformat(date_str)
                dt_kyiv = dt.astimezone(KYIV_TZ)
            except Exception:
                continue

            if dt_kyiv.date() in (today_date, tomorrow_date):
                day_tag = "Сьогодні" if dt_kyiv.date() == today_date else "Завтра"
                events.append(
                    {
                        "title": ev.get("title", "Макро-подія США"),
                        "time_kyiv": f"{day_tag} о {dt_kyiv.strftime('%H:%M')} (Київ)",
                        "forecast": ev.get("forecast") or "—",
                        "previous": ev.get("previous") or "—",
                        "impact": "High",
                    }
                )
    except Exception:
        pass
    return events[:5]


async def fetch_stablecoins_mcap(client: httpx.AsyncClient) -> str | None:
    try:
        r = await client.get(
            "https://stablecoins.llama.fi/stablecoins?includePrices=false",
            timeout=12,
        )
        pegged = r.json().get("peggedAssets", [])
        total_b = sum(
            float(a.get("circulating", {}).get("peggedUSD", 0) or 0)
            for a in pegged[:15]
        ) / 1e9
        if total_b > 0:
            return f"${total_b:.2f} млрд (топ-15 стейблкоїнів за даними DefiLlama)"
    except Exception:
        pass
    return None


async def fetch_filtered_news(client: httpx.AsyncClient) -> tuple[list[dict[str, Any]], list[str]]:
    """Собирает RSS с разных сайтов, отсеивает шум и ранжирует по влиянию."""
    raw_items: list[dict[str, Any]] = []
    sources_ok: list[str] = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=30)

    for source_name, url in RSS_SOURCES:
        try:
            resp = await client.get(
                url,
                timeout=12,
                headers={"User-Agent": "StarCryptoNewsRadar/1.0"},
            )
            feed = feedparser.parse(resp.text)
            if feed.entries:
                sources_ok.append(source_name)
            for entry in feed.entries[:25]:
                title = _clean_html(entry.get("title", ""))
                summary = _clean_html(entry.get("summary", entry.get("description", "")))
                link = entry.get("link", "")
                if not title:
                    continue

                # Проверка даты (если есть)
                published_parsed = entry.get("published_parsed")
                if published_parsed:
                    pub_dt = datetime(*published_parsed[:6], tzinfo=timezone.utc)
                    if pub_dt < cutoff:
                        continue

                combined_lower = f"{title} {summary}".lower()

                # Фильтр мусора / кликбейта / прогнозов
                if any(bad in combined_lower for bad in NOISE_BLACKLIST):
                    continue

                score = 0
                matched_tags: list[str] = []
                for kw, (weight, tag_label) in FUNDAMENTAL_TRIGGERS.items():
                    if re.search(rf"\b{re.escape(kw)}\b", combined_lower):
                        score += weight
                        if tag_label not in matched_tags:
                            matched_tags.append(tag_label)

                if score < 4:
                    continue

                raw_items.append(
                    {
                        "source": source_name,
                        "title": title,
                        "summary": summary[:260],
                        "link": link,
                        "score": score,
                        "tags": matched_tags[:2],
                        "assets": _detect_assets(f"{title} {summary}"),
                    }
                )
        except Exception:
            continue

    # Дедупликация и кросс-подтверждение между разными сайтами
    deduped: list[dict[str, Any]] = []
    for item in sorted(raw_items, key=lambda x: x["score"], reverse=True):
        words = set(re.findall(r"[a-z0-9]{4,}", item["title"].lower()))
        merged = False
        for existing in deduped:
            ex_words = set(re.findall(r"[a-z0-9]{4,}", existing["title"].lower()))
            if words and ex_words and len(words & ex_words) / max(len(words), 1) >= 0.45:
                if item["source"] not in existing["sources"]:
                    existing["sources"].append(item["source"])
                    existing["score"] += 3  # Бонус за подтверждение на разных сайтах
                merged = True
                break
        if not merged:
            item["sources"] = [item["source"]]
            deduped.append(item)

    deduped.sort(key=lambda x: x["score"], reverse=True)
    return deduped[:6], sources_ok


async def _polish_with_ai(
    macro_events: list[dict[str, Any]],
    news_items: list[dict[str, Any]],
    fear_greed: dict[str, Any],
    stable_mcap: str | None,
) -> str | None:
    """Опциональная нейтральная упаковка через бесплатный Gemini или Groq API."""
    if not GEMINI_API_KEY and not GROQ_API_KEY:
        return None

    payload_text = json.dumps(
        {
            "macro_usd_high": macro_events,
            "crypto_news": [
                {
                    "title": n["title"],
                    "summary": n["summary"],
                    "sources": n["sources"],
                    "assets": n["assets"],
                    "category": n["tags"],
                }
                for n in news_items
            ],
            "fear_greed": fear_greed,
            "stablecoins_mcap": stable_mcap,
        },
        ensure_ascii=False,
    )

    system_prompt = (
        "Ти — шеф-редактор закритого крипто-радара. З наданих англомовних фактів відбери 4-5 НАЙЦІКАВІШИХ "
        "та НАЙВПЛИВОВІШИХ подій для ринку (великі фонди/ETF, дії SEC/урядів, макрозвіти США, великі зломи, "
        "реальні грошові потоки, лістинги/розблоки). Дрібні новини та воду ігноруй.\n"
        "СУВОРІ ПРАВИЛА:\n"
        "1. Переклади українською живою, зрозумілою мовою.\n"
        "2. КАТЕГОРИЧНО ЗАБОРОНЕНО давати прогнози (куди піде ціна чи ставка — вище або нижче) чи поради купувати/продавати.\n"
        "3. Формат кожної новини:\n"
        "🔹 <b>Короткий чіпкий заголовок факту</b>\n"
        "   Суть: 1-2 речення з конкретними цифрами/сумами, чому це важливо для ринку.\n"
        "   Активи: тікери | Джерело: назва сайту\n"
        "4. Якщо є макро-події США (High Impact), виділи їх на початку з часом за Києвом (Попереднє vs Прогноз).\n"
        "5. Не використовуй Markdown-решітки (#) або таблиці."
    )

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            if GEMINI_API_KEY:
                url = (
                    "https://generativelanguage.googleapis.com/v1beta/models/"
                    f"gemini-2.0-flash:generateContent?key={GEMINI_API_KEY}"
                )
                resp = await client.post(
                    url,
                    json={
                        "contents": [
                            {"parts": [{"text": f"{system_prompt}\n\nДАНІ:\n{payload_text}"}]}
                        ]
                    },
                )
                data = resp.json()
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                return text.strip()
            if GROQ_API_KEY:
                resp = await client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
                    json={
                        "model": "llama-3.3-70b-versatile",
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": payload_text},
                        ],
                        "temperature": 0.2,
                    },
                )
                data = resp.json()
                return data["choices"][0]["message"]["content"].strip()
    except Exception:
        return None
    return None


def _build_offline_neutral_summary(
    today_label: str,
    macro_events: list[dict[str, Any]],
    news_items: list[dict[str, Any]],
    fear_greed: dict[str, Any],
    stable_mcap: str | None,
) -> str:
    lines = [
        f"📡 КРИПТО-РАДАР НОВИН • {today_label}",
        "Лише факти та події, що потенційно впливають на волатильність (без прогнозів вище/нижче).",
        "",
    ]

    if fear_greed.get("value") is not None:
        lines.append(f"📊 Індекс страху та жадібності: {fear_greed['value']}/100 ({fear_greed['label']})")
    if stable_mcap:
        lines.append(f"💵 Ліквідність стейблкоїнів: {stable_mcap}")
    lines.append("")

    if macro_events:
        lines.append("🏛 МАКРОЕКОНОМІКА США (Висока важливість):")
        for ev in macro_events:
            lines.append(f"⏰ {ev['time_kyiv']} — {ev['title']}")
            lines.append(f"   • Попереднє: {ev['previous']} | Прогноз: {ev['forecast']}")
            lines.append("   • Вплив: підвищена волатильність на всьому ринку в момент публікації.")
        lines.append("")
    else:
        lines.append("🏛 Макрозвіти США (High Impact): на найближчі 24 години важливих публікацій немає.\n")

    if news_items:
        lines.append("🌍 ГОЛОВНІ ФУНДАМЕНТАЛЬНІ ПОДІЇ ЗІ СВІТОВИХ ЗМІ:")
        for idx, n in enumerate(news_items, start=1):
            sources_str = ", ".join(n["sources"])
            assets_str = ", ".join(n["assets"])
            lines.append(f"{idx}. {n['title']}")
            lines.append(f"   • Активи: {assets_str}")
            if n["tags"]:
                lines.append(f"   • Категорія: {', '.join(n['tags'])}")
            lines.append(f"   • Джерело: {sources_str}")
    else:
        lines.append("🌍 Фундаментальних тригерів вищого рівня за останню добу не зафіксовано (ринок у фазі низького новинного шуму).")

    lines.append("\n⚠️ Матеріал має інформаційний характер і не є фінансовою порадою.")
    return "\n".join(lines)


async def generate_daily_digest() -> dict[str, Any]:
    """Собирает данные, фильтрует шум, сохраняет дайджест в БД и возвращает его."""
    now_kyiv = datetime.now(KYIV_TZ)
    digest_date = now_kyiv.strftime("%Y-%m-%d")
    today_label = now_kyiv.strftime("%d.%m.%Y")

    async with httpx.AsyncClient(follow_redirects=True) as client:
        fear_greed = await fetch_fear_greed(client)
        macro_events = await fetch_macro_calendar(client)
        stable_mcap = await fetch_stablecoins_mcap(client)
        news_items, rss_ok = await fetch_filtered_news(client)

    chart_path, _ = await build_and_save_market_card(digest_date)

    sources_list = list(dict.fromkeys(["ForexFactory (USD High)", "CoinGecko Live", "DefiLlama", *rss_ok]))
    sources_used = ", ".join(sources_list)

    ai_text = await _polish_with_ai(macro_events, news_items, fear_greed, stable_mcap)
    if ai_text:
        summary_text = (
            f"📡 КРИПТО-РАДАР • {today_label}\n"
            f"📊 Індекс страху/жадібності: {fear_greed.get('value', '—')}/100 ({fear_greed.get('label', '')})\n\n"
            f"{ai_text}\n\n"
            "📈 На зображенні нижче — актуальна теплова карта ринку (Heatmap) та 7-денні графіки BTC, ETH, SOL, TON.\n"
            "⚠️ Матеріал має інформаційний характер (без прогнозів вище/нижче)."
        )
    else:
        summary_text = _build_offline_neutral_summary(
            today_label, macro_events, news_items, fear_greed, stable_mcap
        )

    title = f"Крипто-Радар за {today_label}"
    items_payload = {
        "macro_events": macro_events,
        "news": news_items,
        "stablecoins_mcap": stable_mcap,
    }

    save_news_digest(
        digest_date=digest_date,
        title=title,
        summary_text=summary_text,
        items_json=json.dumps(items_payload, ensure_ascii=False),
        fear_greed_json=json.dumps(fear_greed, ensure_ascii=False),
        sources_used=sources_used,
        chart_path=chart_path or "",
    )

    return {
        "digest_date": digest_date,
        "title": title,
        "summary_text": summary_text,
        "items": items_payload,
        "fear_greed": fear_greed,
        "sources_used": sources_used,
        "chart_path": chart_path or "",
    }
