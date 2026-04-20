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
from data.store import is_duplicate, save_post, log_health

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

def _make_post_id(page_url: str, text: str, post_url: str = "") -> str:
    """สร้าง Unique ID ป้องกันการดึงซ้ำแบบ 100%"""
    import hashlib
    import re
    
    # ดึงข้อความ 100 ตัวอักษรแรกมาตัดช่องว่างทิ้ง เพื่อใช้ผสมสร้าง ID
    clean_text = re.sub(r'\s+', '', text[:100])
    
    if post_url:
        # ตัดพารามิเตอร์ขยะของ Facebook ทิ้ง
        clean_url = re.sub(r'(&|\?)(__cft__|__tn__|eav|paipv|mibextid)=[^&]*', '', post_url)
        clean_url = clean_url.rstrip("?&/")
        
        # **หัวใจสำคัญ:** ผสมทั้ง URL และข้อความเข้าด้วยกัน! 
        # ต่อให้บอทดึง URL ผิดมาซ้ำกัน แต่ข้อความข่าวต่างกัน ID ก็จะไม่ซ้ำกันแน่นอน
        raw = f"URL::{clean_url}::TEXT::{clean_text}"
    else:
        raw = f"{page_url}::TEXT::{clean_text}"
        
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
    # 1. ลบช่องว่างล่องหน (Zero-width space) ที่ Facebook มักจะใส่คั่นระหว่างคำ
    clean_text = text or ""
    invisible_chars = ['\u200b', '\u200c', '\u200d', '\ufeff', '\u202a', '\u202c', '\u202d']
    for char in invisible_chars:
        clean_text = clean_text.replace(char, '')
    
    # 2. ปรับเป็นตัวเล็กให้หมดเพื่อเทียบง่าย (ภาษาไทยไม่มีผล แต่มีผลกับ Eng)
    clean_text = clean_text.lower()
    matched = []
    
    for kw in keywords:
        if not kw: continue
        kw_lower = kw.lower()
        
        # กรณีที่ 1: หาคำเจอตรงๆ ตามที่ตั้งไว้
        if kw_lower in clean_text:
            matched.append(kw)
        # กรณีที่ 2: ถ้าตั้ง keyword มี # (เช่น #ราคาทอง) แต่ในข่าวเขียนแค่ "ราคาทอง" (ไม่มี #) ก็ให้ดึงมาด้วย
        elif kw_lower.startswith('#'):
            kw_no_hash = kw_lower[1:]
            if kw_no_hash and kw_no_hash in clean_text:
                matched.append(kw)

    # คืนค่ากลับไปโดยป้องกันไม่ให้ keyword ซ้ำกัน
    return list(dict.fromkeys(matched))


def _within_age_limit(post_time_str: str, limit_hours: int) -> bool:
    try:
        txt = (post_time_str or "").lower()
        if not txt: return True
        
        # ถ้าเป็นโพสต์ใหม่มากๆ
        if any(x in txt for x in ["เพิ่ง", "just", "นาที", "minute", " m "]): return True
        
        # ตรวจสอบชั่วโมง (รองรับ "ชม." และ "ชั่วโมง")
        if any(x in txt for x in ["ชั่วโมง", "ชม.", "hour", " h "]):
            import re
            m = re.search(r"(\d+)", txt)
            if m: return int(m.group(1)) <= limit_hours
            return True
            
        # ตรวจสอบวัน
        if any(x in txt for x in ["วัน", "day", " d "]):
            import re
            m = re.search(r"(\d+)", txt)
            if m: return int(m.group(1)) * 24 <= limit_hours
            return False
            
        # กรณีขึ้นเป็นวันที่ หรือเมื่อวาน ให้ยอมผ่านไปก่อน
        if "เมื่อวาน" in txt or "yesterday" in txt:
            return 24 <= limit_hours
            
        return True # ถ้าฟอร์แมตแปลกๆ ให้ถือว่าผ่านไว้ก่อน กันพลาด
    except Exception:
        return True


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
            logger.info("[{}] Found {} post elements (initial)", page_url.split("/")[-1], len(post_elements))

            def _process_elements(elems):
                new_found = 0
                hit_age_limit = False  # ปิดระบบตัดจบเพจ ให้มันเลื่อนหาจนกว่าจะสุดโควต้า Scroll
                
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
                        text_parts = re.split(r'\n(?:\d+\s*ความคิดเห็น|\d+\s*รายการที่แชร์|ถูกใจ\nแสดงความคิดเห็น|Like\nComment)', raw_text)
                        text_content = text_parts[0].strip()
                        text_content = re.split(r'\n(?:ถูกใจ|Like)\n(?:แสดงความคิดเห็น|Comment)\n(?:แชร์|Share|ส่ง|Send)', text_content)[0].strip()

                        if len(text_content) < 1:
                            continue

                        # 3. ตรวจสอบเวลา
                        time_str = ""
                        try:
                            time_el = elem.find_element(By.XPATH, ".//abbr|.//*[@data-utime]|.//span[contains(@id, 'jsc_')]")
                            time_str = time_el.text if time_el else ""
                        except Exception:
                            pass
                            
                        # ถ้าเป็นโพสต์เก่า ให้แค่ 'ข้าม' โพสต์นี้ไป แต่ไม่หยุดการดึงเพจ
                        if respect_age and not _within_age_limit(time_str, age_limit_hours):
                            continue

                        # 4. ตรวจสอบ Keyword
                        matched = _keyword_match(text_content, keywords)
                        if not matched:
                            continue

                        # 5. หาลิงก์โพสต์
                        # 5. หาลิงก์โพสต์ (ปรับให้ฉลาดขึ้น ไม่หลงไปดึงลิงก์รูปโปรไฟล์เพจ)
                        post_url = ""
                        try:
                            # วิธีที่ 1 (แม่นที่สุด): ดึงลิงก์จาก "ตัวเลขเวลา" ของโพสต์โดยตรง
                            if time_el:
                                time_a = time_el.find_element(By.XPATH, "ancestor::a[1]")
                                post_url = time_a.get_attribute("href")
                        except Exception:
                            pass
                            
                        # วิธีที่ 2 (สำรอง): กวาดหาลิงก์ทั่วไป แต่เอาคำว่า /photos/ ออก ป้องกันดึงรูปโปรไฟล์มาซ้ำกัน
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

                        post_id = _make_post_id(page_url, text_content, post_url)
                        
                        if post_id in seen_ids:
                            continue
                        seen_ids.add(post_id)
                        
                        if is_duplicate(post_id):
                            continue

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
                        logger.success("New post found | keywords={} | url={}", matched, post["post_url"])

                    except Exception as e:
                        continue

                return new_found, hit_age_limit

            # Process initial elements
            last_new, hit_age_limit = _process_elements(post_elements)

            max_per_page_effective = max_per_page if max_per_page and max_per_page > 0 else 1000
            max_extra_scrolls = cfg.get("extra_scroll_rounds", 10)
            scroll_round = 0
            
            # ระบบป้องกันการค้าง
            no_new_elem_count = 0
            current_elem_count = len(post_elements)
            
            # เงื่อนไขลูปเลื่อนจอ
            # เงื่อนไขลูปเลื่อนจอ
            while len(results) < max_per_page_effective and scroll_round < max_extra_scrolls and not hit_age_limit:
                scroll_round += 1
                # เพิ่มเวลาสุ่มให้เลื่อนจอช้าลงนิดนึง FB จะได้โหลดข้อมูลทัน
                _human_scroll(driver, 2, delay_min + 1.0, delay_max + 2.0)
                new_elems = _gather_elements()
                
                # ถ้าเลื่อนแล้วไม่เจอโพสต์ใหม่ ให้ลองรออีก 2 วินาทีแล้วดึงซ้ำ
                if len(new_elems) <= current_elem_count:
                    time.sleep(2.0)
                    new_elems = _gather_elements()
                
                # เปลี่ยนความอดทนจาก 3 เป็น 5 รอบ ถ้า 5 รอบติดกันไม่มีอะไรใหม่ถึงจะยอมแพ้
                if len(new_elems) <= current_elem_count:
                    no_new_elem_count += 1
                    if no_new_elem_count >= 5:
                        logger.info("Facebook loaded no new posts after 5 scrolls. Moving to next page.")
                        break
                else:
                    no_new_elem_count = 0
                    
                current_elem_count = len(new_elems)
                last_new, hit_age_limit = _process_elements(new_elems)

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

    # ใช้ Semaphore ควบคุมจำนวนหน้าต่าง Chrome ที่เปิดพร้อมกันตาม config
    concurrent_limit = cfg.get("concurrent_pages", 2)
    sem = asyncio.Semaphore(concurrent_limit)

    async def _scrape_with_sem(url):
        async with sem:
            loop = asyncio.get_running_loop()
            # หน่วงเวลาสุ่ม 1.0-4.0 วินาทีก่อนเริ่มแต่ละเพจ ป้องกันเบราว์เซอร์แย่งไฟล์ Cookies และกัน FB บล็อก
            import random
            await asyncio.sleep(random.uniform(1.0, 4.0))
            return await loop.run_in_executor(
                None, scrape_page_sync, url, keywords, scroll_pages, 
                delay_min, delay_max, age_limit, fb_email, fb_password
            )

    # สร้าง Task และรันพร้อมจัดคิว
    tasks = [asyncio.create_task(_scrape_with_sem(url)) for url in pages]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    all_posts: list[dict] = []
    for r in results:
        if isinstance(r, list): 
            all_posts.extend(r)
        else: 
            logger.error("Page scrape exception: {}", r)

    logger.info("Scrape job complete — {} new posts total", len(all_posts))
    return all_posts