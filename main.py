"""
main.py — Entry point for FB News Scraper
Run:  python main.py
      python main.py --scrape-once    (single scrape, no web UI)
"""
import sys
import asyncio
import uvicorn
from loguru import logger

logger.add("logs/app.log", rotation="10 MB", retention="7 days", level="INFO", encoding="utf-8")


def main():
    if "--scrape-once" in sys.argv:
        # Headless one-shot scrape (useful for cron)
        from data.store import init_db
        from scraper.fb_scraper import run_scrape_job
        from webhook.sender import dispatch_posts
        from config.settings import load_config

        async def _run():
            init_db()
            cfg   = load_config()
            posts = await run_scrape_job(cfg)
            await dispatch_posts(posts, cfg)
            logger.info("One-shot complete — {} posts", len(posts))

        asyncio.run(_run())
    else:
        # Full web UI + scheduler
        uvicorn.run(
            "web.app:app",
            host="0.0.0.0",
            port=8000,
            reload=False,
            log_level="info",
        )


if __name__ == "__main__":
    main()
