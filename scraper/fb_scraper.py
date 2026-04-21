"""
scraper/fb_scraper.py — Selenium-based Facebook scraper
"""
import asyncio
import hashlib
import json
import random
import re
import time
from pathlib import Path
from typing import Optional
from datetime import datetime
from urllib.parse import urlparse
import unicodedata

from loguru import logger
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from webdriver_manager.chrome import ChromeDriverManager

from config.settings import load_config
from data.store import is_duplicate, is_duplicate_by_url, save_post, log_health

# Lazy import เพื่อเลี่ยง circular import
def _update_status(page_url: str = None, page_idx: int = 0, total: int = 0, running: bool = False):
    try:
        from scraper.scheduler import _current_status
        _current_status["pages_scraped"] = page_idx
        _current_status["total_pages"] = total
        _current_status["running"] = running
    except Exception:
        pass

# ─── Pools ──────────────────────────────────────────────────────────────────
VIEWPORT_POOL = [
    {"width": 1280, "height": 800},
    {"width": 1366, "height": 768},
    {"width": 1440, "height": 900},
    {"width": 1920, "height": 1080},
    {"width": 1536, "height": 864},
]

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4_1) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4.1 Safari/605.1.15",
]

LOCALE_POOL = ["th-TH", "en-US", "en-GB"]
TIMEZONE_POOL = ["Asia/Bangkok", "Asia/Singapore", "America/New_York"]

COOKIES_PATH = Path("data/fb_cookies.json")

# ─── Helpers ────────────────────────────────────────────────────────────────

def _normalize_text_for_id(text: str) -> str:
    """ทำความสะอาด text เพื่อใช้สร้าง post_id ให้สม่ำเสมอ

    ลบเฉพาะ:
    - Zero-width characters ที่ Facebook ใส่มา
    - ช่องว่างเกิน (multiple spaces -> single space)
    - ช่องว่างหัว-ท้าย
    - ปรับเป็นตัวเล็ก

    ไม่ลบช่องว่างระหว่างคำ เพราะทำให้โพสต์ต่างกันดูเหมือนกัน
    """
    if not text:
        return ""

    # 1. ลบ zero-width characters ที่ Facebook มักใส่มา
    invisible_chars = ['\u200b', '\u200c', '\u200d', '\ufeff', '\u202a', '\u202c', '\u202d', '\u200e', '\u200f']
    clean = text
    for char in invisible_chars:
        clean = clean.replace(char, '')

    # 2. ลดช่องว่างเกิน (แต่ยังเก็บช่องว่างระหว่างคำ)
    clean = re.sub(r'\s+', ' ', clean).strip()

    # 3. ปรับเป็นตัวเล็ก
    clean = clean.lower()

    return clean


def _make_post_id(page_url: str, text: str, post_url: str = "") -> str:
    """สร้าง Unique ID ป้องกันการดึงซ้ำแบบ 100%

    IMPORTANT: ใช้ page_url + text เป็นหลัก ไม่ใช้ post_url เพื่อป้องกันปัญหา
    เมื่อหลายเพจแชร์ลิงก์ข่าวเดียวกัน (เช่น เพจ A และ B แชร์ลิงก์ข่าวจากแหล่งเดียวกัน)
    ถ้าใช้ post_url จะทำให้ post_id ซ้ำกัน แต่เราต้องการนับเป็นโพสต์แยกกัน per page

    ใช้ text 1000 ตัวแรก เพื่อแยกแยะโพสต์ที่ต่างกันได้ดีขึ้น
    """
    import hashlib

    # ทำความสะอาด text ก่อนสร้าง ID (ใช้ 1000 ตัวอักษรแรก เพื่อความแม่นยำ)
    clean_text = _normalize_text_for_id(text[:1000])

    raw = f"PAGE::{page_url}::TEXT::{clean_text}"

    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def _human_scroll(driver, pages: int, delay_min: float, delay_max: float):
    for i in range(pages):
        try:
            driver.find_element(By.TAG_NAME, "body").send_keys(Keys.PAGE_DOWN)
        except Exception:
            driver.execute_script("window.scrollBy(0, window.innerHeight);")
        delay = random.uniform(delay_min, delay_max)
        logger.debug("Scroll {}/{} — waiting {:.1f}s", i + 1, pages, delay)
        time.sleep(delay)


def _keyword_match(text: str, keywords: list) -> list:
    """ตรวจสอบว่า text มี keywords ใดบ้าง

    รองรับ:
    - ลบ zero-width characters ที่ Facebook ใส่มา
    - Match แบบ case-insensitive
    - hashtag โดยไม่มี # ก็ match ได้
    - คำที่มีช่องว่างล่องหนคั่นกลาง (เช่น "พื่ อไทย" ที่ FB แยกคำ)
    """
    if not text:
        return []

    # 1. ลบช่องว่างล่องหน (Zero-width space) ที่ Facebook มักจะใส่คั่นระหว่างคำ
    clean_text = text or ""
    invisible_chars = ['\u200b', '\u200c', '\u200d', '\ufeff', '\u202a', '\u202c', '\u202d']
    for char in invisible_chars:
        clean_text = clean_text.replace(char, '')

    # 2. ลบช่องว่างปกติทั้งหมด เพื่อจับคำที่อาจถูกแยกด้วยช่องว่าง
    # เช่น "พื่ อ ไทย" -> "เพื่อไทย"
    text_no_spaces = re.sub(r'\s+', '', clean_text)

    # 3. ปรับเป็นตัวเล็กให้หมด
    clean_text = clean_text.lower()
    text_no_spaces = text_no_spaces.lower()

    matched = []

    for kw in keywords:
        if not kw:
            continue
        kw_clean = kw.strip().lower()
        kw_no_spaces = re.sub(r'\s+', '', kw_clean)

        # กรณีที่ 1: หาคำเจอตรงๆ (มีช่องว่างปกติ)
        if kw_clean in clean_text:
            matched.append(kw.strip())
        # กรณีที่ 2: หาแบบไม่มีช่องว่าง (จับคำที่ FB แวกด้วยช่องว่างล่องหน)
        elif kw_no_spaces and kw_no_spaces in text_no_spaces:
            matched.append(kw.strip())
        # กรณีที่ 3: ถ้า keyword มี # (เช่น #ราคาทอง) แต่ในข่าวเขียนแค่ "ราคาทอง" (ไม่มี #)
        elif kw_clean.startswith('#'):
            kw_no_hash = kw_clean[1:]
            kw_no_hash_no_spaces = re.sub(r'\s+', '', kw_no_hash)
            if kw_no_hash_no_spaces and (kw_no_hash_no_spaces in text_no_spaces or kw_no_hash in clean_text):
                matched.append(kw.strip())

    # คืนค่ากลับไปโดยป้องกันไม่ให้ keyword ซ้ำกัน (preserve order)
    return list(dict.fromkeys(matched))


def _within_age_limit(post_time_str: str, limit_hours: int) -> bool:
    """ตรวจสอบว่าโพสต์อยู่ในระยะเวลาที่กำหนดหรือไม่

    Returns:
        True = โพสต์อยู่ในระยะที่อนุญาต (ควรดึง)
        False = โพสต์เก่าเกินไป (ควรข้าม)
    """
    try:
        txt = (post_time_str or "").lower().strip()
        if not txt:
            # ไม่มีข้อมูลเวลา = ให้ผ่านไว้ก่อน
            return True

        # โพสต์ใหม่มากๆ
        if any(x in txt for x in ["เพิ่ง", "just", "นาที", "minute", " m "]):
            return True

        # ตรวจสอบชั่วโมง (รองรับ "ชม." และ "ชั่วโมง")
        if any(x in txt for x in ["ชั่วโมง", "ชม.", "hour", " h "]):
            m = re.search(r"(\d+)", txt)
            if m:
                hours = int(m.group(1))
                return hours <= limit_hours
            return True  # ไม่เจอตัวเลข = ให้ผ่าน

        # ตรวจสอบวัน
        if any(x in txt for x in ["วัน", "day", " d "]):
            m = re.search(r"(\d+)", txt)
            if m:
                days = int(m.group(1))
                # อนุญาตให้เท่ากับ limit_hours พอดี (เช่น 24 ชม. = 1 วัน)
                return days * 24 <= limit_hours
            # ไม่เจอตัวเลข อาจเป็น "วันนี้" หรือ "เมื่อวาน"
            if "วันนี้" in txt or "today" in txt:
                return True
            if "เมื่อวาน" in txt or "yesterday" in txt:
                return 24 <= limit_hours
            # ถ้าเขียนแค่ "วัน..." โดยไม่มีตัวเลข = ให้ผ่านไว้ก่อน
            return True

        # ตรวจสอบสัปดาห์
        if any(x in txt for x in ["สัปดาห์", "week", " อาทิตย์ "]):
            m = re.search(r"(\d+)", txt)
            if m:
                weeks = int(m.group(1))
                return weeks * 7 * 24 <= limit_hours

        # ตรวจสอบเดือน (โพสต์เก่าแน่นอน ถ้า limit เป็นชั่วโมง)
        if any(x in txt for x in ["เดือน", "month", " ม."]):
            return False

        # ถ้าฟอร์แมตแปลกๆ ไม่รู้จัก = ให้ผ่านไว้ก่อน กันพลาด
        return True
    except Exception as e:
        logger.warning("Error parsing time '{}': {}", post_time_str, e)
        return True  # Fail safe = ให้ผ่าน


# ─── Driver factory & login ─────────────────────────────────────────────────


def _new_driver(cfg: dict):
    ua = random.choice(USER_AGENTS)
    vp = random.choice(VIEWPORT_POOL)
    locale = random.choice(LOCALE_POOL)

    chrome_options = Options()
    chrome_options.add_argument(f"--user-agent={ua}")
    chrome_options.add_argument(f"--window-size={vp['width']},{vp['height']}")
    chrome_options.add_argument(f"--lang={locale}")
    if cfg.get("headless", True):
        chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
    chrome_options.add_experimental_option("useAutomationExtension", False)

    driver = webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=chrome_options)
    driver.set_window_size(vp["width"], vp["height"])

    try:
        if COOKIES_PATH.exists():
            driver.get("https://www.facebook.com")
            with open(COOKIES_PATH, "r") as f:
                cookies = json.load(f)
            for c in cookies:
                try:
                    c = {k: v for k, v in c.items() if k in ("name", "value", "path", "domain", "expiry", "secure", "httpOnly")}
                    driver.add_cookie(c)
                except Exception:
                    pass
    except Exception:
        pass

    return driver


def fb_login(driver, email: str, password: str) -> bool:
    if not email or not password:
        logger.info("No Facebook credentials configured — skipping login")
        return False
    try:
        driver.get("https://www.facebook.com/login")
        time.sleep(random.uniform(1.5, 3.0))

        email_input = None
        pass_input = None
        try:
            email_input = driver.find_element(By.NAME, "email")
        except Exception:
            try:
                email_input = driver.find_element(By.CSS_SELECTOR, 'input[type="email"]')
            except Exception:
                pass
        try:
            pass_input = driver.find_element(By.NAME, "pass")
        except Exception:
            try:
                pass_input = driver.find_element(By.CSS_SELECTOR, 'input[type="password"]')
            except Exception:
                pass

        if not email_input or not pass_input:
            logger.error("Login inputs not found on Facebook login page")
            return False

        email_input.clear()
        email_input.send_keys(email)
        time.sleep(random.uniform(0.3, 0.8))
        pass_input.clear()
        pass_input.send_keys(password)
        time.sleep(random.uniform(0.5, 1.2))

        clicked = False
        btn_selectors = [
            (By.NAME, "login"),
            (By.CSS_SELECTOR, 'button[type="submit"]'),
            (By.ID, "loginbutton"),
            (By.CSS_SELECTOR, 'button[data-testid="royal_login_button"]'),
            (By.XPATH, '//button[contains(. , "Log In") or contains(. , "Log in") or contains(. , "เข้าสู่ระบบ") or contains(. , "ลงชื่อเข้าใช้")]'),
            (By.XPATH, '//div[@role="button" and (contains(. , "Log In") or contains(. , "Log in") or contains(. , "เข้าสู่ระบบ") or contains(. , "ลงชื่อเข้าใช้"))]'),
            (By.CSS_SELECTOR, 'input[type="submit"]'),
        ]
        for by, sel in btn_selectors:
            try:
                btn = driver.find_element(by, sel)
                try:
                    btn.click()
                except Exception:
                    driver.execute_script("arguments[0].click();", btn)
                clicked = True
                break
            except Exception:
                continue

        if not clicked:
            try:
                pass_input.send_keys(Keys.ENTER)
                clicked = True
                logger.debug("Submitted login via Enter key fallback")
            except Exception:
                pass

        if not clicked:
            logger.error("Login button not found")
            return False

        time.sleep(random.uniform(2.0, 4.0))

        try:
            cookies = driver.get_cookies()
            COOKIES_PATH.parent.mkdir(exist_ok=True)
            with open(COOKIES_PATH, "w") as f:
                json.dump(cookies, f)
        except Exception:
            pass

        logger.success("Facebook login successful — cookies saved")
        return True
    except Exception as e:
        logger.error("Login failed: {}", e)
        return False


# ─── Single-page scrape (synchronous) ────────────────────────────────────────


def scrape_page_sync(
    page_url: str,
    keywords: list,
    scroll_pages: int,
    delay_min: float,
    delay_max: float,
    age_limit_hours: int,
    fb_email: str,
    fb_password: str,
) -> list[dict]:
    results: list[dict] = []
    cfg = load_config()
    retry_cfg = cfg.get("retry", {"max_retries": 2, "backoff_seconds": 3})
    max_retries = retry_cfg.get("max_retries", 2)
    backoff = retry_cfg.get("backoff_seconds", 3)
    respect_age = cfg.get("respect_age_limit", True)

    for attempt in range(1, max_retries + 1):
        driver = None
        try:
            driver = _new_driver(cfg)

            driver.get("https://www.facebook.com")
            time.sleep(random.uniform(1.0, 2.5))
            try:
                if "login" in driver.current_url or driver.find_elements(By.NAME, "email"):
                    logger.info("Not logged in — attempting login")
                    ok = fb_login(driver, fb_email, fb_password)
                    if not ok:
                        raise RuntimeError("Login failed")
            except Exception:
                pass

            logger.info("Navigating to {}", page_url)
            driver.get(page_url)
            time.sleep(random.uniform(2.0, 4.0))

            try:
                btns = driver.find_elements(By.XPATH, '//button[contains(. , "Allow all cookies") or @data-testid="cookie-policy-dialog-accept-button"]')
                if btns:
                    btns[0].click()
                    time.sleep(0.8)
            except Exception:
                pass

            _human_scroll(driver, scroll_pages, delay_min, delay_max)

            max_per_page = cfg.get("max_posts_per_page", 10)
            seen_ids = set()

            def _gather_elements():
                # ใช้ XPath หา div role="article" ที่ไม่มีบรรพบุรุษเป็น article อีกที (กันดึงคอมเมนต์)
                els = driver.find_elements(By.XPATH, '//div[@role="article" and not(ancestor::div[@role="article"])]')
                if not els:
                    els = driver.find_elements(By.CSS_SELECTOR, 'div[data-pagelet^="ProfileTimeline"] div[role="article"]')
                return els

            post_elements = _gather_elements()
            logger.info("[{}] Found {} post elements (initial) - will match {} keywords",
                       page_url.split("/")[-1], len(post_elements), len(keywords))
            logger.debug("Keywords to match: {}", keywords)

            def _process_elements(elems):
                new_found = 0
                hit_age_limit = False

                for elem in elems:
                    try:
                        # 1. กดปุ่ม 'ดูเพิ่มเติม'
                        try:
                            script = '''
                            const root = arguments[0];
                            const labels = ['ดูเพิ่มเติม','ดูต่อ','See more','อ่านต่อ','อ่านเพิ่มเติม'];
                            let clicked = 0;
                            const nodes = root.querySelectorAll('div[role="button"], span');
                            nodes.forEach(n => {
                                try {
                                    const t = (n.innerText || '').trim();
                                    if (labels.includes(t)) {
                                        n.click(); clicked++;
                                    }
                                } catch(e) {}
                            });
                            return clicked;
                            '''
                            clicked = driver.execute_script(script, elem)
                            if clicked:
                                time.sleep(1.2)
                        except Exception:
                            pass

                        # 2. ดึงข้อความและตัดคอมเมนต์ทิ้ง
                        raw_text = elem.text or ""
                        text_content = raw_text.strip()

                        # ลบส่วนที่เป็นคอมเมนต์และ interaction ออก
                        lines = text_content.split('\n')
                        content_lines = []
                        for line in lines:
                            line_stripped = line.strip()
                            if re.match(r'^\d+\s*(ความคิดเห็น|comment|share|แชร์|ถูกใจ|like)', line_stripped, re.IGNORECASE):
                                break
                            if re.match(r'^(ความคิดเห็น|comment|แสดงความคิดเห็น)', line_stripped, re.IGNORECASE):
                                break
                            content_lines.append(line)

                        text_content = '\n'.join(content_lines).strip()

                        if len(text_content) < 5:
                            continue

                        # 3. ตรวจสอบเวลา
                        time_str = ""
                        time_el = None
                        try:
                            time_el = elem.find_element(By.XPATH, ".//abbr|.//*[@data-utime]|.//span[contains(@id, 'jsc_')]")
                            time_str = time_el.text if time_el else ""
                        except Exception:
                            pass

                        if respect_age and not _within_age_limit(time_str, age_limit_hours):
                            logger.debug("Post skipped due to age: {}", time_str[:30] if time_str else "unknown")
                            continue

                        # 4. ตรวจสอบ Keyword
                        matched = _keyword_match(text_content, keywords)
                        if not matched:
                            logger.debug("No keyword match in post ({} chars)", len(text_content))
                            continue

                        logger.info("✓ Matched keywords: {} in post ({} chars)", matched, len(text_content))

                        # 5. หาลิงก์โพสต์
                        post_url = ""
                        if time_el:
                            try:
                                time_a = time_el.find_element(By.XPATH, "ancestor::a[1]")
                                post_url = time_a.get_attribute("href")
                            except Exception:
                                pass

                        if not post_url:
                            try:
                                for a in elem.find_elements(By.TAG_NAME, "a"):
                                    href = a.get_attribute("href") or ""
                                    if ("/posts/" in href or "/videos/" in href or "story_fbid=" in href
                                        or "/p/" in href or "/reel/" in href or "/watch" in href):
                                        if "comment_id=" not in href and "reply_comment_id=" not in href:
                                            post_url = href
                                            break
                            except Exception:
                                pass

                        # 6. สร้าง post_id และตรวจสอบ duplicate (2 ชั้นเท่านั้น)
                        post_id = _make_post_id(page_url, text_content, post_url)

                        # ชั้นที่ 1: เช็คจาก database ด้วย post_id หรือ post_url+page_url
                        if is_duplicate(post_id, page_url=page_url, post_url=post_url):
                            logger.debug("Duplicate post (database or same url+page) - skipping")
                            continue

                        # ชั้นที่ 2: เช็ค seen_ids (ใน session นี้)
                        if post_id in seen_ids:
                            logger.debug("Duplicate post_id (session) - skipping")
                            continue
                        seen_ids.add(post_id)

                        post = {
                            "id": post_id,
                            "page_url": page_url,
                            "post_url": post_url,
                            "text": text_content[:800],
                            "matched_keywords": matched,
                        }
                        save_post(post_id, page_url, post["post_url"], post["text"], matched)
                        results.append(post)
                        new_found += 1
                        logger.success("New post #{}/{} | keywords={} | text_preview={} | url={}",
                                      new_found, max_per_page if max_per_page and max_per_page > 0 else 1000, matched,
                                      text_content[:100].replace('\n', ' '), post["post_url"])

                    except Exception as e:
                        logger.debug("Error processing element: {}", e)
                        continue

                return new_found, hit_age_limit

            # Process initial elements
            last_new, hit_age_limit = _process_elements(post_elements)

            max_per_page_effective = max_per_page if max_per_page and max_per_page > 0 else 1000
            max_extra_scrolls = cfg.get("extra_scroll_rounds", 200)
            scroll_round = 0

            # ระบบป้องกันการค้าง
            no_new_elem_count = 0
            current_elem_count = len(post_elements)
            posts_from_last_scroll = 0

            # เงื่อนไขลูปเลื่อนจอ: เลื่อนจนกว่าจะ
            # 1. ครบโควต้า posts
            # 2. ครบโควต้า scrolls
            # 3. ไม่เจอ element ใหม่เลย 5 รอบติด
            while len(results) < max_per_page_effective and scroll_round < max_extra_scrolls:
                scroll_round += 1
                logger.debug("Scroll round {}/{} — current posts={}, elements={}",
                           scroll_round, max_extra_scrolls, len(results), current_elem_count)

                # เพิ่มเวลาสุ่มให้เลื่อนจอช้าลงนิดนึง FB จะได้โหลดข้อมูลทัน
                _human_scroll(driver, 2, delay_min + 1.0, delay_max + 2.0)
                new_elems = _gather_elements()

                # ถ้าเลื่อนแล้วไม่เจอโพสต์ใหม่ ให้ลองรออีก 2 วินาทีแล้วดึงซ้ำ
                if len(new_elems) <= current_elem_count:
                    time.sleep(2.0)
                    new_elems = _gather_elements()

                # เปลี่ยนความอดทน: ถ้า 5 รอบติดกันไม่มี element ใหม่ถึงจะยอมแพ้
                if len(new_elems) <= current_elem_count:
                    no_new_elem_count += 1
                    if no_new_elem_count >= 5:
                        logger.info("Facebook loaded no new posts after 5 scrolls. Moving to next page.")
                        break
                else:
                    no_new_elem_count = 0

                current_elem_count = len(new_elems)
                prev_results_count = len(results)
                last_new, _ = _process_elements(new_elems)
                posts_from_last_scroll = len(results) - prev_results_count

                # Log สรุปผลการ scroll
                if posts_from_last_scroll > 0:
                    logger.info("Scroll #{} found {} new post(s) — total={}",
                               scroll_round, posts_from_last_scroll, len(results))

            if driver:
                try: driver.quit()
                except Exception: pass

            log_health("ok", f"Scraped {page_url} — {len(results)} new posts")
            return results

        except Exception as e:
            logger.warning("Error scraping {}: {}", page_url, e)
            log_health("error", f"Scraping failed for {page_url}: {e}")
            if driver:
                try: driver.quit()
                except Exception: pass
            if attempt < max_retries:
                time.sleep(backoff * attempt)

    return results

# ─── Orchestrator (async) ───────────────────────────────────────────────────

async def run_scrape_job(cfg: Optional[dict] = None) -> list[dict]:
    if cfg is None: cfg = load_config()

    pages = cfg["pages"]
    keywords = cfg["keywords"]
    scroll_pages = cfg["scroll_pages"]
    delay_min = cfg["scroll_delay_min"]
    delay_max = cfg["scroll_delay_max"]
    age_limit = cfg["post_age_limit_hours"]

    fb_email = cfg["facebook"]["email"]
    fb_password = cfg["facebook"]["password"]

    all_posts: list[dict] = []
    total_pages = len(pages)

    # รันทีละเพจตามลำดับ เพื่อให้แสดงสถานะได้ถูกต้อง
    for idx, page_url in enumerate(pages):
        _update_status(page_idx=idx, total=total_pages, running=True)
        logger.info("📍 Scraping page {}/{}: {}", idx + 1, total_pages, page_url.split("/")[-1])

        try:
            loop = asyncio.get_running_loop()
            import random
            # หน่วงเวลาสุ่ม 1.0-4.0 วินาทีก่อนเริ่มแต่ละเพจ
            await asyncio.sleep(random.uniform(1.0, 4.0))

            posts = await loop.run_in_executor(
                None, scrape_page_sync, page_url, keywords, scroll_pages,
                delay_min, delay_max, age_limit, fb_email, fb_password
            )
            all_posts.extend(posts)
        except Exception as e:
            logger.error("Error scraping page {}: {}", page_url, e)

    logger.info("Scrape job complete — {} new posts total", len(all_posts))
    _update_status(page_idx=total_pages, total=total_pages, running=False)
    return all_posts