"""
scraper/scheduler.py — APScheduler job runner + health monitor
"""
import asyncio
import time
from datetime import datetime
from loguru import logger
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from config.settings import load_config
from data.store import log_health, get_last_health
from scraper.fb_scraper import run_scrape_job
from webhook.sender import dispatch_posts

_scheduler: AsyncIOScheduler = None
_last_run_ts: float = 0
_current_status: dict = {
    "running": False,
    "pages_scraped": 0,
    "total_pages": 0,
    "next_run_at": 0,
    "last_run_started": None,
    "last_run_finished": None,
    "last_run_new_posts": 0,
}


async def _job():
    global _last_run_ts, _current_status
    logger.info("⏰ Scheduled scrape started at {}", datetime.now().strftime("%H:%M:%S"))
    cfg = load_config()
    _current_status["running"] = True
    _current_status["last_run_started"] = time.time()
    _current_status["total_pages"] = len(cfg.get("pages", []))
    _current_status["pages_scraped"] = 0

    try:
        posts = await run_scrape_job(cfg)
        if posts:
            await dispatch_posts(posts, cfg)
        _last_run_ts = time.time()
        _current_status["last_run_finished"] = time.time()
        _current_status["last_run_new_posts"] = len(posts)
        _current_status["running"] = False
        log_health("ok", f"Job finished — {len(posts)} new posts")
    except Exception as e:
        logger.error("Scheduled job error: {}", e)
        log_health("error", str(e))
        _current_status["running"] = False


async def _health_watcher():
    """Alert if last successful run is too old."""
    cfg = load_config()
    if not cfg["health_check"]["enabled"]:
        return
    threshold = cfg["health_check"]["alert_after_minutes"] * 60
    last = get_last_health()
    age = time.time() - last.get("ts", 0)
    if age > threshold and last.get("status") != "ok":
        msg = f"⚠️ FB Scraper health warning: last OK run was {int(age/60)} minutes ago"
        logger.warning(msg)
        # Send alert via Telegram if configured
        wh = cfg.get("webhook", {})
        if wh.get("telegram_bot_token") and wh.get("telegram_chat_id"):
            import httpx
            url = f"https://api.telegram.org/bot{wh['telegram_bot_token']}/sendMessage"
            async with httpx.AsyncClient(timeout=10) as client:
                await client.post(url, json={"chat_id": wh["telegram_chat_id"], "text": msg})


def start_scheduler():
    global _scheduler
    cfg = load_config()
    interval = cfg.get("check_interval_minutes", 30)

    _scheduler = AsyncIOScheduler()
    _scheduler.add_job(_job, "interval", minutes=interval, id="scrape_job", max_instances=1)
    _scheduler.add_job(_health_watcher, "interval", minutes=15, id="health_job")
    _scheduler.start()
    logger.info("Scheduler started — interval={}min", interval)
    return _scheduler


def stop_scheduler():
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")


async def run_now() -> dict:
    """Trigger an immediate scrape (called from API)."""
    cfg = load_config()
    try:
        posts = await run_scrape_job(cfg)
        if posts:
            await dispatch_posts(posts, cfg)
        return {"status": "ok", "new_posts": len(posts)}
    except Exception as e:
        logger.error("run_now error: {}", e)
        return {"status": "error", "message": str(e)}


def get_status() -> dict:
    """Get current scraper status for UI display."""
    global _current_status, _last_run_ts
    cfg = load_config()
    interval_sec = cfg.get("check_interval_minutes", 30) * 60

    if _last_run_ts > 0:
        next_run = _last_run_ts + interval_sec
        _current_status["next_run_at"] = next_run
    else:
        _current_status["next_run_at"] = time.time() + interval_sec

    return {
        "running": _current_status["running"],
        "pages_scraped": _current_status["pages_scraped"],
        "total_pages": _current_status["total_pages"],
        "next_run_at": _current_status["next_run_at"],
        "last_run_started": _current_status["last_run_started"],
        "last_run_finished": _current_status["last_run_finished"],
        "last_run_new_posts": _current_status["last_run_new_posts"],
    }
