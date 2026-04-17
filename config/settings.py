"""
config/settings.py — Central configuration for FB News Scraper
"""
import json
from pathlib import Path
from pydantic_settings import BaseSettings
from pydantic import Field
from typing import List, Dict, Optional

CONFIG_PATH = Path(__file__).parent / "config.json"

DEFAULT_CONFIG = {
    "pages": [
        "https://www.facebook.com/mononewsth",
        "https://www.facebook.com/MorningNewsTV3"
    ],
    "keywords": [
        "เพื่อไทย",
        "แพทองธาร",
        "ทักษิณ",
        "เศรษฐา",
        "พรรคเพื่อไทย",
        "#ข่าวการเมือง",
        "#เพื่อไทย"
    ],
    "scroll_pages": 10,
    "max_posts_per_page": 10,
    "scroll_delay_min": 2.5,
    "scroll_delay_max": 6.0,
    "headless": True,
    "post_age_limit_hours": 24,
    "respect_age_limit": True,
    "check_interval_minutes": 30,
    "concurrent_pages": 3,
    "webhook": {
        "telegram_bot_token": "",
        "telegram_chat_id": "",
        "discord_webhook_url": ""
    },
    "facebook": {
        "email": "",
        "password": ""
    },
    "retry": {
        "max_retries": 3,
        "backoff_seconds": 60
    },
    "health_check": {
        "enabled": True,
        "alert_after_minutes": 90
    }
}


def load_config() -> dict:
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            stored = json.load(f)
        # Deep merge with defaults
        merged = {**DEFAULT_CONFIG, **stored}
        merged["webhook"] = {**DEFAULT_CONFIG["webhook"], **stored.get("webhook", {})}
        merged["facebook"] = {**DEFAULT_CONFIG["facebook"], **stored.get("facebook", {})}
        merged["retry"] = {**DEFAULT_CONFIG["retry"], **stored.get("retry", {})}
        merged["health_check"] = {**DEFAULT_CONFIG["health_check"], **stored.get("health_check", {})}
        return merged
    else:
        save_config(DEFAULT_CONFIG)
        return DEFAULT_CONFIG.copy()


def save_config(cfg: dict):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
