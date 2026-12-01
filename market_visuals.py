"""
Генератор визуальной тепловой карты рынка (Heatmap) и графиков цен (BTC, ETH, SOL, TON)
на базе живых данных CoinGecko API + Pillow.
"""
import io
import base64
from datetime import datetime
from typing import Any

import httpx
import pytz
from PIL import Image, ImageDraw, ImageFont

from config import DATA_DIR, TIMEZONE

KYIV_TZ = pytz.timezone(TIMEZONE)
CHARTS_DIR = DATA_DIR / "charts"
CHARTS_DIR.mkdir(parents=True, exist_ok=True)


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf"]
        if bold
        else ["C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf"]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    return ImageFont.load_default()


async def fetch_market_snapshot() -> list[dict[str, Any]]:
    """Получает топ монет + TON с текущими ценами, 24h % и 7d sparkline."""
    url = (
        "https://api.coingecko.com/api/v3/coins/markets"
        "?vs_currency=usd&ids=bitcoin,ethereum,solana,binancecoin,ripple,the-open-network,"
        "cardano,avalanche-2,dogecoin,chainlink,sui,arbitrum"
        "&order=market_cap_desc&per_page=12&page=1&sparkline=true&price_change_percentage=24h"
    )
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get(url)
        r.raise_for_status()
        data = r.json()
    return data


def _tile_color(pct: float) -> tuple[int, int, int]:
    if pct >= 5:
        return (16, 145, 85)
    if pct >= 1.5:
        return (22, 118, 72)
    if pct >= 0:
        return (26, 86, 60)
    if pct <= -5:
        return (185, 38, 48)
    if pct <= -1.5:
        return (145, 36, 46)
    return (102, 38, 46)


def _format_price(p: float) -> str:
    if p >= 1000:
        return f"${p:,.0f}"
    if p >= 10:
        return f"${p:,.2f}"
    return f"${p:,.3f}"


def render_market_card(coins: list[dict[str, Any]]) -> tuple[bytes, str]:
    """Рисует единую карточку: сверху Heatmap (12 активов), снизу 4 графика (BTC, ETH, SOL, TON)."""
    W, H = 1200, 920
    img = Image.new("RGB", (W, H), (11, 15, 25))
    draw = ImageDraw.Draw(img)

    f_title = _load_font(28, bold=True)
    f_sub = _load_font(17, bold=False)
    f_sym_lg = _load_font(26, bold=True)
    f_pct_lg = _load_font(22, bold=True)
    f_sym_sm = _load_font(20, bold=True)
    f_pct_sm = _load_font(16, bold=False)

    now_str = datetime.now(KYIV_TZ).strftime("%d.%m.%Y %H:%M Київ")
    draw.text((32, 24), "CRYPTO MARKET HEATMAP & TOP CHARTS", fill=(243, 246, 252), font=f_title)
    draw.text((32, 60), f"Live дані на {now_str} • Зелений = ріст 24г, Червоний = падіння 24г", fill=(147, 161, 190), font=f_sub)

    # === 1. ТЕПЛОВАЯ КАРТА (HEATMAP) ===
    # Сетка 4x3 в области y=[100..540]
    by_sym = {c["symbol"].upper(): c for c in coins}
    ordered_syms = ["BTC", "ETH", "SOL", "BNB", "XRP", "TON", "DOGE", "ADA", "AVAX", "LINK", "SUI", "ARB"]
    tiles = [by_sym[s] for s in ordered_syms if s in by_sym]
    # Если каких-то нет, дополним тем что пришло
    for c in coins:
        if c not in tiles and len(tiles) < 12:
            tiles.append(c)

    pad = 10
    grid_x, grid_y = 32, 102
    grid_w, grid_h = W - 64, 430
    cols, rows = 4, 3
    cell_w = (grid_w - pad * (cols - 1)) // cols
    cell_h = (grid_h - pad * (rows - 1)) // rows

    for idx, c in enumerate(tiles[:12]):
        r_idx = idx // cols
        c_idx = idx % cols
        x0 = grid_x + c_idx * (cell_w + pad)
        y0 = grid_y + r_idx * (cell_h + pad)
        x1, y1 = x0 + cell_w, y0 + cell_h

        pct = float(c.get("price_change_percentage_24h") or 0.0)
        price = float(c.get("current_price") or 0.0)
        sym = c["symbol"].upper()
        bg = _tile_color(pct)

        draw.rounded_rectangle([x0, y0, x1, y1], radius=14, fill=bg, outline=(255, 255, 255, 30), width=1)
        sign = "+" if pct >= 0 else ""
        draw.text((x0 + 18, y0 + 18), sym, fill=(255, 255, 255), font=f_sym_lg)
        draw.text((x0 + 18, y0 + 52), f"{sign}{pct:.2f}%", fill=(235, 250, 240) if pct >= 0 else (255, 225, 225), font=f_pct_lg)
        draw.text((x0 + 18, y0 + 88), _format_price(price), fill=(215, 225, 240), font=f_sub)

    # === 2. МИНИ-ГРАФИКИ ЦЕН (7 ДНЕЙ) ДЛЯ BTC, ETH, SOL, TON ===
    draw.text((32, 560), "7-DAY PRICE CHARTS (BTC / ETH / SOL / TON)", fill=(243, 246, 252), font=f_sym_sm)

    chart_syms = ["BTC", "ETH", "SOL", "TON"]
    chart_coins = [by_sym[s] for s in chart_syms if s in by_sym]
    c_cols = 2
    c_w = (W - 64 - 16) // 2
    c_h = 148
    cy_start = 598

    for idx, c in enumerate(chart_coins[:4]):
        rc = idx // c_cols
        cc = idx % c_cols
        x0 = 32 + cc * (c_w + 16)
        y0 = cy_start + rc * (c_h + 14)
        x1, y1 = x0 + c_w, y0 + c_h

        draw.rounded_rectangle([x0, y0, x1, y1], radius=14, fill=(19, 26, 42), outline=(45, 58, 88), width=1)

        sym = c["symbol"].upper()
        price = float(c.get("current_price") or 0.0)
        pct = float(c.get("price_change_percentage_24h") or 0.0)
        sign = "+" if pct >= 0 else ""
        line_color = (16, 185, 129) if pct >= 0 else (239, 68, 68)

        draw.text((x0 + 16, y0 + 14), f"{sym}/USDT", fill=(243, 246, 252), font=f_sym_sm)
        draw.text((x0 + 16, y0 + 42), _format_price(price), fill=(243, 246, 252), font=f_pct_lg)
        draw.text((x0 + 16, y0 + 74), f"24г: {sign}{pct:.2f}%", fill=line_color, font=f_pct_sm)

        spark = (c.get("sparkline_in_7d") or {}).get("price") or []
        if len(spark) > 2:
            # Берем последние 48 точек для плавного читаемого графика
            pts_raw = spark[-48:]
            mn, mx = min(pts_raw), max(pts_raw)
            span = (mx - mn) if mx > mn else 1.0
            gx0, gy0 = x0 + 175, y0 + 22
            gw, gh = c_w - 195, c_h - 44

            coords = []
            for i, val in enumerate(pts_raw):
                px = gx0 + int(i * gw / (len(pts_raw) - 1))
                py = gy0 + gh - int(((val - mn) / span) * gh)
                coords.append((px, py))

            draw.line(coords, fill=line_color, width=3)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    png_bytes = buf.getvalue()
    b64 = base64.b64encode(png_bytes).decode("ascii")
    return png_bytes, f"data:image/png;base64,{b64}"


async def build_and_save_market_card(date_key: str) -> tuple[str | None, str | None]:
    """Генерирует и сохраняет PNG на диск, возвращает (path_str, data_url)."""
    try:
        coins = await fetch_market_snapshot()
        png_bytes, data_url = render_market_card(coins)
        out_path = CHARTS_DIR / f"market_{date_key}.png"
        out_path.write_bytes(png_bytes)
        return str(out_path), data_url
    except Exception:
        return None, None
