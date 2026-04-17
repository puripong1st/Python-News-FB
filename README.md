# 📰 FB News Scraper — ระบบติดตามข่าวเพื่อไทย

ระบบ scrape ข่าวจาก Facebook Page ด้วย Playwright + FastAPI + HTMX  
ส่ง webhook ไปยัง Telegram / Discord อัตโนมัติ

---

## 🗂️ โครงสร้างโปรเจกต์

```
fb_news_scraper/
├── main.py                  # Entry point
├── requirements.txt
├── setup.sh
├── config/
│   ├── settings.py          # โหลด/บันทึก config
│   └── config.json          # (สร้างอัตโนมัติ)
├── scraper/
│   ├── fb_scraper.py        # Playwright scraper หลัก
│   └── scheduler.py         # APScheduler + health check
├── webhook/
│   └── sender.py            # ส่ง Telegram / Discord
├── data/
│   ├── store.py             # SQLite database
│   └── news.db              # (สร้างอัตโนมัติ)
├── web/
│   └── app.py               # FastAPI + HTMX UI
└── logs/
    └── app.log
```

---

## 🚀 วิธีติดตั้ง

```bash
# 1. Clone / วางโฟลเดอร์
cd fb_news_scraper

# 2. ติดตั้ง dependencies
bash setup.sh

# หรือทีละขั้น:
pip install -r requirements.txt
playwright install chromium
```

---

## ⚙️ การตั้งค่า

### วิธีที่ 1: ผ่าน Web UI (แนะนำ)
```bash
python main.py
# เปิด http://localhost:8000/config-ui
```

### วิธีที่ 2: แก้ config/config.json โดยตรง
```json
{
  "pages": [
    "https://www.facebook.com/mononewsth",
    "https://www.facebook.com/MorningNewsTV3"
  ],
  "keywords": [
    "เพื่อไทย",
    "แพทองธาร",
    "ทักษิณ",
    "#ข่าวการเมือง"
  ],
  "scroll_pages": 10,
  "scroll_delay_min": 2.5,
  "scroll_delay_max": 6.0,
  "post_age_limit_hours": 24,
  "check_interval_minutes": 30,
  "concurrent_pages": 3,
  "webhook": {
    "telegram_bot_token": "YOUR_BOT_TOKEN",
    "telegram_chat_id": "-100XXXXXXXXX",
    "discord_webhook_url": "https://discord.com/api/webhooks/..."
  },
  "facebook": {
    "email": "your@email.com",
    "password": "yourpassword"
  }
}
```

---

## 🎯 การรันระบบ

```bash
# รัน Web UI + Scheduler (แนะนำ)
python main.py

# รัน scrape ครั้งเดียว (สำหรับ cron job)
python main.py --scrape-once

# ตั้ง cron รันทุก 30 นาที
*/30 * * * * cd /path/to/fb_news_scraper && python main.py --scrape-once
```

---

## 🌐 Web UI

| URL | คำอธิบาย |
|-----|---------|
| `http://localhost:8000/` | Dashboard + กราฟ keyword |
| `http://localhost:8000/posts` | ตารางโพสทั้งหมด |
| `http://localhost:8000/config-ui` | แก้ไข config ผ่าน UI |
| `http://localhost:8000/api/run-now` | POST: รัน scrape ทันที |
| `http://localhost:8000/api/stats` | GET: สถิติ JSON |
| `http://localhost:8000/api/health` | GET: health check |
| `http://localhost:8000/api/docs` | Swagger API docs |

---

## 📲 ตั้งค่า Telegram Bot

1. คุยกับ `@BotFather` → `/newbot` → รับ Token
2. เพิ่ม bot เข้า channel/group
3. หา Chat ID: `https://api.telegram.org/bot<TOKEN>/getUpdates`
4. ใส่ Token และ Chat ID ใน config

---

## 🔧 Features

| Feature | รายละเอียด |
|---------|-----------|
| **Stealth** | Random UA, viewport, locale, timezone, hidden webdriver flag |
| **Human scroll** | Random delay 2.5–6s + mouse movement |
| **Cookie reuse** | เซฟ session จาก login ครั้งแรก |
| **Dedup** | SHA-256 hash ป้องกันโพสซ้ำ |
| **Keyword filter** | ตรงทั้ง text และ #hashtag |
| **Concurrent** | scrape หลายเพจพร้อมกัน (semaphore) |
| **Retry** | retry 3 ครั้ง + exponential backoff |
| **Health check** | แจ้งเตือน Telegram ถ้าระบบหยุดนานเกินกำหนด |
| **Web UI** | FastAPI + HTMX ไม่ต้อง refresh หน้า |
| **Webhook** | Telegram + Discord พร้อมกัน |

---

## ⚠️ ข้อควรระวัง

1. **ใช้ Facebook account สำรอง** ไม่ใช่ account หลัก
2. **อย่า scroll เร็วเกินไป** — ตั้ง delay ≥ 2 วินาที
3. **Facebook อาจ block** ถ้ารัน scrape บ่อยเกินไป — แนะนำ ≥ 30 นาทีต่อครั้ง
4. ใช้เพื่อ **ติดตามข่าวสาธารณะ** เท่านั้น

---

## 🔮 อยากเพิ่มความละเอียดกว่านี้?

| Feature | วิธีเพิ่ม |
|---------|---------|
| **Proxy rotation** | เพิ่ม proxy list + หมุน IP ทุก session |
| **2FA / OTP login** | ใช้ `pyotp` + account ที่เปิด TOTP |
| **Image/Video detection** | ตรวจว่าโพสมี media ก่อนส่ง |
| **Full-text storage** | เก็บ text เต็มใน PostgreSQL |
| **Multi-account rotation** | หมุน Facebook accounts หลายบัญชี |
| **LINE Notify** | เพิ่ม webhook ไปยัง LINE |
| **Export CSV/Excel** | เพิ่ม `/api/export` endpoint |
| **Docker** | ใช้ `mcr.microsoft.com/playwright/python` image |
