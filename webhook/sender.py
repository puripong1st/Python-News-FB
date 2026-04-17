"""
webhook/sender.py — Send posts to Telegram and/or Discord
"""
import asyncio
import httpx
from loguru import logger
from data.store import mark_sent


def _format_message(post: dict) -> str:
    kw_str  = " | ".join(post.get("matched_keywords", []))
    page    = post["page_url"].split("/")[-1]
    link    = post.get("post_url", "")
    text    = post.get("text", "")[:400]
    return (
        f"📢 *ข่าวจาก* `{page}`\n"
        f"🔑 Keywords: `{kw_str}`\n\n"
        f"{text}...\n\n"
        f"🔗 {link}"
    )


async def send_telegram(post: dict, token: str, chat_id: str) -> bool:
    if not token or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": _format_message(post),
        "parse_mode": "Markdown",
        "disable_web_page_preview": False,
    }
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code == 200:
                logger.success("Telegram ✓ | {}", post["id"])
                return True
            else:
                logger.warning("Telegram error {}: {}", resp.status_code, resp.text)
                return False
    except Exception as e:
        logger.error("Telegram send failed: {}", e)
        return False


async def send_discord(post: dict, webhook_url: str) -> bool:
    if not webhook_url:
        return False
    page   = post["page_url"].split("/")[-1]
    kw_str = ", ".join(post.get("matched_keywords", []))
    embed = {
        "title": f"📢 ข่าวจาก {page}",
        "description": post.get("text", "")[:700],
        "url": post.get("post_url", ""),
        "color": 0x1877F2,  # Facebook blue
        "fields": [
            {"name": "🔑 Keywords", "value": kw_str or "-", "inline": True},
            {"name": "🌐 เพจ", "value": post["page_url"], "inline": True},
            {"name": "🔗 Post URL", "value": post.get("post_url", "-"), "inline": False},
        ],
        "footer": {"text": "FB News Scraper By PRP"},
    }
    # Don't send the raw post URL as top-level content; include it in the embed instead.
    # Also extract any external "อ่านข่าว" link from the post text and add as a field.
    import re
    text = post.get("text", "") or ""
    external_links = re.findall(r'https?://\S+', text)
    ext_link = None
    for l in external_links:
        if 'facebook.com' not in l:
            ext_link = l
            break
    if ext_link:
        embed.setdefault("fields", []).append({"name": "🔗 อ่านข่าว", "value": ext_link, "inline": False})

    payload = {"embeds": [embed]}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(webhook_url, json=payload)
            if resp.status_code in (200, 204):
                logger.success("Discord ✓ | {}", post["id"])
                return True
            else:
                logger.warning("Discord error {}: {}", resp.status_code, resp.text)
                return False
    except Exception as e:
        logger.error("Discord send failed: {}", e)
        return False


async def dispatch_posts(posts: list[dict], cfg: dict):
    """Send all new posts via configured webhooks."""
    wh = cfg.get("webhook", {})
    tg_token   = wh.get("telegram_bot_token", "")
    tg_chat    = wh.get("telegram_chat_id", "")
    dc_url     = wh.get("discord_webhook_url", "")

    for post in posts:
        sent = False
        if tg_token and tg_chat:
            ok = await send_telegram(post, tg_token, tg_chat)
            sent = sent or ok
        if dc_url:
            ok = await send_discord(post, dc_url)
            sent = sent or ok
        if sent:
            mark_sent(post["id"])
        await asyncio.sleep(0.5)  # Rate-limit friendly
