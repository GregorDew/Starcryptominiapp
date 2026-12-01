import asyncio
import logging

import pytz
import uvicorn
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from bot import broadcast_daily_news, build_dispatcher, configure_bot_menu_button, create_bot
from config import HOST, NEWS_SEND_HOUR, NEWS_SEND_MINUTE, PORT, TIMEZONE
from database import init_db
from server import app as fastapi_app
from server import set_bot_instance

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("main")


async def run_all() -> None:
    init_db()
    bot = create_bot()
    set_bot_instance(bot)

    # Планировщик ежедневной рассылки новостей в 12:00 по Киеву
    scheduler = AsyncIOScheduler(timezone=pytz.timezone(TIMEZONE))
    scheduler.add_job(
        broadcast_daily_news,
        trigger=CronTrigger(hour=NEWS_SEND_HOUR, minute=NEWS_SEND_MINUTE),
        args=[bot],
        id="daily_news_radar",
        replace_existing=True,
    )
    scheduler.start()
    logger.info(
        f"Планировщик новостей запущен: ежедневно в {NEWS_SEND_HOUR:02d}:{NEWS_SEND_MINUTE:02d} ({TIMEZONE})"
    )

    uv_config = uvicorn.Config(
        fastapi_app,
        host=HOST,
        port=PORT,
        log_level="info",
    )
    uv_server = uvicorn.Server(uv_config)

    tasks = [asyncio.create_task(uv_server.serve())]
    if bot:
        dp = build_dispatcher()
        await bot.delete_webhook(drop_pending_updates=True)
        await configure_bot_menu_button(bot)
        tasks.append(asyncio.create_task(dp.start_polling(bot)))
        logger.info("Telegram-бот запущен (polling).")

    await asyncio.gather(*tasks)


if __name__ == "__main__":
    try:
        asyncio.run(run_all())
    except KeyboardInterrupt:
        logger.info("Остановка приложения...")
