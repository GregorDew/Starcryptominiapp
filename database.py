import secrets
import sqlite3
import string
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from config import DB_PATH

_LOCK = threading.Lock()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).isoformat()


@contextmanager
def get_conn():
    with _LOCK:
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT DEFAULT '',
                first_name TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS purchases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                product_id TEXT NOT NULL,
                stars_paid INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT 'stars',
                code_used TEXT,
                telegram_payment_charge_id TEXT DEFAULT '',
                expires_at TEXT,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_purchases_user_prod
                ON purchases(user_id, product_id);

            CREATE TABLE IF NOT EXISTS promo_codes (
                code TEXT PRIMARY KEY,
                product_id TEXT NOT NULL,
                target_user_id INTEGER NOT NULL,
                custom_price_stars INTEGER NOT NULL DEFAULT 0,
                created_by INTEGER NOT NULL,
                note TEXT DEFAULT '',
                is_used INTEGER NOT NULL DEFAULT 0,
                used_by INTEGER,
                used_at TEXT,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_promo_target
                ON promo_codes(target_user_id, is_used);

            CREATE TABLE IF NOT EXISTS slide_progress (
                user_id INTEGER NOT NULL,
                course_id TEXT NOT NULL,
                last_slide_num INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (user_id, course_id)
            );

            CREATE TABLE IF NOT EXISTS news_digests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                digest_date TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                summary_text TEXT NOT NULL,
                items_json TEXT NOT NULL,
                fear_greed_json TEXT NOT NULL DEFAULT '{}',
                sources_used TEXT NOT NULL DEFAULT '',
                chart_path TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                sent_count INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS waitlist (
                user_id INTEGER NOT NULL,
                course_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (user_id, course_id)
            );
            """
        )
        # Безопасная миграция для существующих БД
        for alter_sql in [
            "ALTER TABLE purchases ADD COLUMN telegram_payment_charge_id TEXT DEFAULT ''",
            "ALTER TABLE news_digests ADD COLUMN chart_path TEXT DEFAULT ''",
        ]:
            try:
                conn.execute(alter_sql)
            except sqlite3.OperationalError:
                pass


def upsert_user(user_id: int, username: str = "", first_name: str = "") -> None:
    now = _utc_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO users (user_id, username, first_name, created_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = CASE WHEN excluded.username != '' THEN excluded.username ELSE users.username END,
                first_name = CASE WHEN excluded.first_name != '' THEN excluded.first_name ELSE users.first_name END,
                last_seen_at = excluded.last_seen_at
            """,
            (user_id, username or "", first_name or "", now, now),
        )


def get_user_purchased_courses(user_id: int) -> set[str]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT product_id FROM purchases
            WHERE user_id = ? AND product_id != 'sub_news_30d'
              AND (expires_at IS NULL OR expires_at > ?)
            """,
            (user_id, _utc_iso()),
        ).fetchall()
        return {r["product_id"] for r in rows}


def has_course_access(user_id: int, course_id: str) -> bool:
    return course_id in get_user_purchased_courses(user_id)


def get_news_subscription_status(user_id: int) -> dict[str, Any]:
    now = _utc_now()
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT expires_at FROM purchases
            WHERE user_id = ? AND product_id = 'sub_news_30d' AND expires_at IS NOT NULL
            ORDER BY expires_at DESC LIMIT 1
            """,
            (user_id,),
        ).fetchone()

    if not row or not row["expires_at"]:
        return {"active": False, "expires_at": None, "days_left": 0}

    exp = datetime.fromisoformat(row["expires_at"])
    if exp <= now:
        return {"active": False, "expires_at": row["expires_at"], "days_left": 0}

    delta = exp - now
    days_left = max(1, delta.days + (1 if delta.seconds > 0 else 0))
    return {"active": True, "expires_at": row["expires_at"], "days_left": days_left}


def grant_product(
    user_id: int,
    product_id: str,
    stars_paid: int = 0,
    source: str = "stars",
    code_used: str | None = None,
    charge_id: str = "",
) -> str | None:
    """Выдает доступ к курсу или продлевает месячную подписку на 30 дней."""
    now = _utc_now()
    expires_at: str | None = None

    with get_conn() as conn:
        if product_id == "sub_news_30d":
            row = conn.execute(
                """
                SELECT expires_at FROM purchases
                WHERE user_id = ? AND product_id = 'sub_news_30d' AND expires_at IS NOT NULL
                ORDER BY expires_at DESC LIMIT 1
                """,
                (user_id,),
            ).fetchone()
            base_dt = now
            if row and row["expires_at"]:
                prev_exp = datetime.fromisoformat(row["expires_at"])
                if prev_exp > now:
                    base_dt = prev_exp
            expires_at = (base_dt + timedelta(days=30)).isoformat()

        conn.execute(
            """
            INSERT INTO purchases (
                user_id, product_id, stars_paid, source, code_used,
                telegram_payment_charge_id, expires_at, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                product_id,
                stars_paid,
                source,
                code_used,
                charge_id or "",
                expires_at,
                now.isoformat(),
            ),
        )
    return expires_at


def get_last_star_payment(user_id: int | None = None) -> dict[str, Any] | None:
    with get_conn() as conn:
        if user_id is not None:
            row = conn.execute(
                """
                SELECT * FROM purchases
                WHERE user_id = ? AND telegram_payment_charge_id != '' AND stars_paid > 0
                ORDER BY id DESC LIMIT 1
                """,
                (user_id,),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT * FROM purchases
                WHERE telegram_payment_charge_id != '' AND stars_paid > 0
                ORDER BY id DESC LIMIT 1
                """
            ).fetchone()
        return dict(row) if row else None


def delete_purchase_by_id(purchase_id: int) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM purchases WHERE id = ?", (purchase_id,))


def clear_user_purchases(user_id: int) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM purchases WHERE user_id = ?", (user_id,))


def _generate_random_code() -> str:
    alphabet = string.ascii_uppercase + string.digits
    p1 = "".join(secrets.choice(alphabet) for _ in range(4))
    p2 = "".join(secrets.choice(alphabet) for _ in range(4))
    return f"GIFT-{p1}-{p2}"


def create_promo_code(
    product_id: str,
    target_user_id: int,
    custom_price_stars: int,
    created_by: int,
    note: str = "",
) -> str:
    now = _utc_iso()
    with get_conn() as conn:
        for _ in range(10):
            code = _generate_random_code()
            exists = conn.execute(
                "SELECT 1 FROM promo_codes WHERE code = ?", (code,)
            ).fetchone()
            if not exists:
                conn.execute(
                    """
                    INSERT INTO promo_codes (
                        code, product_id, target_user_id, custom_price_stars,
                        created_by, note, is_used, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (
                        code,
                        product_id,
                        int(target_user_id),
                        max(0, int(custom_price_stars)),
                        int(created_by),
                        note.strip(),
                        now,
                    ),
                )
                return code
    raise RuntimeError("Не удалось сгенерировать уникальный код")


def validate_promo_code(code: str, user_id: int) -> tuple[bool, str, dict[str, Any] | None]:
    clean_code = code.strip().upper()
    if not clean_code:
        return False, "Введіть код активації.", None

    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM promo_codes WHERE code = ?", (clean_code,)
        ).fetchone()

    if not row:
        return False, "Код не знайдено. Перевірте правильність введення.", None

    if row["is_used"]:
        return False, "Цей код уже було використано раніше.", None

    if int(row["target_user_id"]) != int(user_id):
        return (
            False,
            f"Цей персональний код прив'язаний до іншого акаунту (не до вашого ID {user_id}).",
            None,
        )

    return True, "OK", dict(row)


def mark_promo_code_used(code: str, user_id: int) -> bool:
    clean_code = code.strip().upper()
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE promo_codes
            SET is_used = 1, used_by = ?, used_at = ?
            WHERE code = ? AND is_used = 0 AND target_user_id = ?
            """,
            (int(user_id), _utc_iso(), clean_code, int(user_id)),
        )
        return cur.rowcount > 0


def list_promo_codes(limit: int = 40) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM promo_codes ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def get_slide_progress(user_id: int, course_id: str) -> int:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT last_slide_num FROM slide_progress WHERE user_id = ? AND course_id = ?",
            (user_id, course_id),
        ).fetchone()
        return int(row["last_slide_num"]) if row else 1


def save_slide_progress(user_id: int, course_id: str, slide_num: int) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO slide_progress (user_id, course_id, last_slide_num, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, course_id) DO UPDATE SET
                last_slide_num = excluded.last_slide_num,
                updated_at = excluded.updated_at
            """,
            (user_id, course_id, slide_num, _utc_iso()),
        )


def toggle_waitlist(user_id: int, course_id: str) -> bool:
    with get_conn() as conn:
        exists = conn.execute(
            "SELECT 1 FROM waitlist WHERE user_id = ? AND course_id = ?",
            (user_id, course_id),
        ).fetchone()
        if exists:
            conn.execute(
                "DELETE FROM waitlist WHERE user_id = ? AND course_id = ?",
                (user_id, course_id),
            )
            return False
        conn.execute(
            "INSERT INTO waitlist (user_id, course_id, created_at) VALUES (?, ?, ?)",
            (user_id, course_id, _utc_iso()),
        )
        return True


def get_user_waitlist(user_id: int) -> set[str]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT course_id FROM waitlist WHERE user_id = ?", (user_id,)
        ).fetchall()
        return {r["course_id"] for r in rows}


def get_active_news_subscribers() -> list[int]:
    now = _utc_iso()
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT user_id FROM purchases
            WHERE product_id = 'sub_news_30d' AND expires_at IS NOT NULL AND expires_at > ?
            """,
            (now,),
        ).fetchall()
        return [int(r["user_id"]) for r in rows]


def save_news_digest(
    digest_date: str,
    title: str,
    summary_text: str,
    items_json: str,
    fear_greed_json: str,
    sources_used: str,
    chart_path: str = "",
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO news_digests (
                digest_date, title, summary_text, items_json,
                fear_greed_json, sources_used, chart_path, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(digest_date) DO UPDATE SET
                title = excluded.title,
                summary_text = excluded.summary_text,
                items_json = excluded.items_json,
                fear_greed_json = excluded.fear_greed_json,
                sources_used = excluded.sources_used,
                chart_path = excluded.chart_path
            """,
            (
                digest_date,
                title,
                summary_text,
                items_json,
                fear_greed_json,
                sources_used,
                chart_path,
                _utc_iso(),
            ),
        )


def save_manual_news_alert(title: str, summary_text: str) -> str:
    """Сохраняет ручное оповещение от админа в ленту новостей без перезаписи выпуска 12:00."""
    now = _utc_now()
    digest_key = now.strftime("%Y-%m-%d_%H%M%S")
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO news_digests (
                digest_date, title, summary_text, items_json,
                fear_greed_json, sources_used, chart_path, created_at
            )
            VALUES (?, ?, ?, '{}', '{}', 'Адміністратор', '', ?)
            """,
            (digest_key, title, summary_text, now.isoformat()),
        )
    return digest_key


def update_digest_sent_count(digest_date: str, sent_count: int) -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE news_digests SET sent_count = ? WHERE digest_date = ?",
            (sent_count, digest_date),
        )


def get_latest_news_digests(limit: int = 14) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM news_digests ORDER BY digest_date DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def get_admin_stats() -> dict[str, Any]:
    now = _utc_iso()
    with get_conn() as conn:
        users_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        total_stars = conn.execute(
            "SELECT COALESCE(SUM(stars_paid), 0) FROM purchases"
        ).fetchone()[0]
        basic_count = conn.execute(
            "SELECT COUNT(DISTINCT user_id) FROM purchases WHERE product_id = 'course_basic'"
        ).fetchone()[0]
        pro_count = conn.execute(
            "SELECT COUNT(DISTINCT user_id) FROM purchases WHERE product_id = 'course_pro'"
        ).fetchone()[0]
        active_subs = conn.execute(
            "SELECT COUNT(DISTINCT user_id) FROM purchases WHERE product_id = 'sub_news_30d' AND expires_at > ?",
            (now,),
        ).fetchone()[0]
        active_codes = conn.execute(
            "SELECT COUNT(*) FROM promo_codes WHERE is_used = 0"
        ).fetchone()[0]

    return {
        "users_count": users_count,
        "total_stars_earned": total_stars,
        "basic_buyers": basic_count,
        "pro_buyers": pro_count,
        "active_news_subs": active_subs,
        "unused_promo_codes": active_codes,
    }
