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

def _make_post_id(page_url: str, text: str) -> str:
    raw = f"{page_url}::{text[:200]}"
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
    def _norm(s: str) -> str:
        try:
            s = s or ""
            s = unicodedata.normalize('NFKD', s)
            s = ''.join(ch for ch in s if not unicodedata.combining(ch))
            s = s.lower()
            s = re.sub(r'[^0-9a-zA-Zก-๙#]+', ' ', s)
            return s
        except Exception:
            return (s or "").lower()

    text_norm = _norm(text)
    matched = []
    for kw in keywords:
        kl = _norm(kw)
        if kl and kl in text_norm:
            matched.append(kw)
    return matched


def _within_age_limit(post_time_str: str, limit_hours: int) -> bool:
    try:
        txt = (post_time_str or "").lower()
        if "นาที" in txt or "minute" in txt:
            return True
        if "ชั่วโมง" in txt or "hour" in txt:
            m = re.search(r"(\d+)", txt)
            if m:
                return int(m.group(1)) <= limit_hours
            return True
        if "วัน" in txt or "day" in txt:
            m = re.search(r"(\d+)", txt)
            if m:
                return int(m.group(1)) * 24 <= limit_hours
            return True
        return True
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
    # headless can be disabled via config for live debugging
    if cfg.get("headless", True):
        chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
    chrome_options.add_experimental_option("useAutomationExtension", False)

    driver = webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=chrome_options)
    driver.set_window_size(vp["width"], vp["height"])

    # Load cookies if present (must be on same domain)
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
    # If no credentials configured, skip login
    if not email or not password:
        logger.info("No Facebook credentials configured — skipping login")
        return False
    try:
        driver.get("https://www.facebook.com/login")
        time.sleep(random.uniform(1.5, 3.0))

        # Try common input selectors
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

        # Try several login button selectors (cover different FB variants)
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

        # Fallback: press Enter in password field (works on many FB variants)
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

        # Save cookies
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

            # Ensure logged in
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

            # Dismiss cookie dialogs
            try:
                btns = driver.find_elements(By.XPATH, '//button[contains(. , "Allow all cookies") or @data-testid="cookie-policy-dialog-accept-button"]')
                if btns:
                    btns[0].click()
                    time.sleep(0.8)
            except Exception:
                pass

            # Scroll initial amount
            _human_scroll(driver, scroll_pages, delay_min, delay_max)

            # collect posts up to max_posts_per_page, performing extra scrolls if needed
            max_per_page = cfg.get("max_posts_per_page", 10)
            seen_ids = set()

            def _gather_elements():
                els = driver.find_elements(By.CSS_SELECTOR, '[data-pagelet^="FeedUnit"], div[role="article"]')
                if not els:
                    els = driver.find_elements(By.CSS_SELECTOR, 'div[class*="x1yztbdb"]')
                return els

            post_elements = _gather_elements()
            logger.info("[{}] Found {} post elements (initial)", page_url.split("/")[-1], len(post_elements))

            def _process_elements(elems):
                new_found = 0
                hit_age_limit = False
                for elem in elems:
                    try:
                        # Expand collapsed content ("ดูเพิ่มเติม" / "See more") inside the post
                        try:
                            script = '''
                            const root = arguments[0];
                            const labels = ['ดูเพิ่มเติม','ดูต่อ','See more','อ่านต่อ','อ่านเพิ่มเติม'];
                            let clicked = 0;
                            const nodes = root.querySelectorAll('*');
                            nodes.forEach(n => {
                                try {
                                    const t = (n.innerText || '').trim();
                                    for (let lbl of labels) {
                                        if (t.includes(lbl)) {
                                            try { n.click(); clicked++; } catch(e) { try { n.dispatchEvent(new MouseEvent('click',{bubbles:true})); clicked++; } catch(e){} }
                                            break;
                                        }
                                    }
                                } catch(e) {}
                            });
                            return clicked;
                            '''
                            try:
                                clicked = driver.execute_script(script, elem)
                                if clicked:
                                    logger.debug("Expanded {} 'see more' nodes inside post", clicked)
                                    time.sleep(0.35 * int(clicked))
                            except Exception:
                                pass
                        except Exception:
                            pass

                        text_content = elem.text or ""
                        if len(text_content) < 1:
                            logger.debug("Post skipped — too short text: {}", repr(text_content[:80]))
                            continue

                        # time
                        time_str = ""
                        try:
                            time_el = elem.find_element(By.XPATH, ".//abbr|.//*[@data-utime]|.//span[@id]")
                            time_str = time_el.text if time_el else ""
                        except Exception:
                            pass
                        if respect_age and not _within_age_limit(time_str, age_limit_hours):
                            logger.debug("Post skipped — older than age limit: {}", time_str)
                            hit_age_limit = True
                            continue

                        # Also collect anchor texts, image alts and aria-labels to improve matching
                        try:
                            extra_parts = []
                            for a in elem.find_elements(By.TAG_NAME, "a"):
                                try:
                                    t = a.text
                                    if t:
                                        extra_parts.append(t)
                                except Exception:
                                    pass
                            for im in elem.find_elements(By.TAG_NAME, "img"):
                                try:
                                    alt = im.get_attribute("alt") or im.get_attribute("aria-label")
                                    if alt:
                                        extra_parts.append(alt)
                                except Exception:
                                    pass
                            candidate_text = text_content + " " + " ".join(extra_parts)
                        except Exception:
                            candidate_text = text_content

                        matched = _keyword_match(candidate_text, keywords)
                        if not matched:
                            logger.debug("Post did not match keywords — snippet='{}'", candidate_text[:160])
                            continue

                        post_url = ""
                        try:
                            link_el = elem.find_element(By.XPATH, './/a[contains(@href, "/posts/") or contains(@href, "story_fbid") or contains(@href, "permalink")]')
                            post_url = link_el.get_attribute("href") or ""
                            if post_url.startswith("/"):
                                post_url = "https://www.facebook.com" + post_url
                        except Exception:
                            pass

                        post_id = _make_post_id(page_url, text_content)
                        if post_id in seen_ids:
                            continue
                        seen_ids.add(post_id)
                        if is_duplicate(post_id):
                            logger.debug("Post is duplicate (id={}) — url={}", post_id, post_url)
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
                        logger.debug("Post parse error: {}", e)
                        continue

                return new_found, hit_age_limit

            def _scrape_mbasic(driver, page_url, keywords, max_needed):
                """Fallback: load mbasic.facebook.com version of the page and parse simpler HTML for posts."""
                try:
                    u = urlparse(page_url)
                    path = u.path.strip('/')
                    if not path:
                        return 0
                    mbasic = f"https://mbasic.facebook.com/{path}"
                    logger.info("MBASIC fallback: navigating to {}", mbasic)
                    driver.get(mbasic)
                    time.sleep(2.0)
                    # find anchors that link to individual posts
                    anchors = driver.find_elements(By.XPATH, "//a[contains(@href,'/story.php') or contains(@href,'/posts/') or contains(@href,'/permalink.php') or contains(@href,'/photo.php')]")
                    found = 0
                    for a in anchors:
                        try:
                            href = a.get_attribute('href') or ''
                            # get surrounding text by ascending to nearest container
                            try:
                                container = a.find_element(By.XPATH, './ancestor::div[2]')
                                text = container.text or ''
                            except Exception:
                                text = a.text or ''

                            # expand short links and normalize
                            candidate = text
                            matched = _keyword_match(candidate, keywords)
                            if not matched:
                                continue
                            post_url = href
                            post_id = _make_post_id(page_url, candidate)
                            if post_id in seen_ids:
                                continue
                            seen_ids.add(post_id)
                            if is_duplicate(post_id):
                                continue
                            post = {
                                'id': post_id,
                                'page_url': page_url,
                                'post_url': post_url,
                                'text': candidate[:800],
                                'matched_keywords': matched,
                            }
                            save_post(post_id, page_url, post_url, post['text'], matched)
                            results.append(post)
                            found += 1
                            logger.success('MBASIC New post | keywords={} | url={}', matched, post_url)
                            if max_needed and len(results) >= max_needed:
                                break
                        except Exception:
                            continue
                    return found
                except Exception as e:
                    logger.debug('MBASIC fallback error: {}', e)
                    return 0

            # process initial batch and track new found
            last_new, hit_age_limit = _process_elements(post_elements)

            # If not enough posts, perform extra scroll passes until no new matches
            max_per_page_effective = max_per_page if max_per_page and max_per_page > 0 else 1000
            max_extra_scrolls = cfg.get("extra_scroll_rounds", 10)
            scroll_round = 0
            while len(results) < max_per_page_effective and scroll_round < max_extra_scrolls and not hit_age_limit:
                scroll_round += 1
                _human_scroll(driver, 2, delay_min, delay_max)
                new_elems = _gather_elements()
                logger.debug("After extra scroll {} found {} elements", scroll_round, len(new_elems))
                last_new, hit_age_limit = _process_elements(new_elems)

            if driver:
                try:
                    driver.quit()
                except Exception:
                    pass

            log_health("ok", f"Scraped {page_url} — {len(results)} new posts")
            return results

        except Exception as e:
            logger.warning("[Attempt {}/{}] Error scraping {}: {}", attempt, max_retries, page_url, e)
            log_health("error", f"Attempt {attempt} failed for {page_url}: {e}")
            if driver:
                try:
                    driver.quit()
                except Exception:
                    pass
            if attempt < max_retries:
                wait = backoff * attempt
                logger.info("Retrying in {}s ...", wait)
                time.sleep(wait)

    return results


# ─── Orchestrator (async) ───────────────────────────────────────────────────

async def run_scrape_job(cfg: Optional[dict] = None) -> list[dict]:
    """Async wrapper that runs synchronous scrape jobs in threads and returns aggregated posts."""
    if cfg is None:
        cfg = load_config()

    pages = cfg["pages"]
    keywords = cfg["keywords"]
    scroll_pages = cfg["scroll_pages"]
    delay_min = cfg["scroll_delay_min"]
    delay_max = cfg["scroll_delay_max"]
    age_limit = cfg["post_age_limit_hours"]

    fb_email = cfg["facebook"]["email"]
    fb_password = cfg["facebook"]["password"]

    loop = asyncio.get_running_loop()
    tasks = [
        loop.run_in_executor(None, scrape_page_sync, url, keywords, scroll_pages, delay_min, delay_max, age_limit, fb_email, fb_password)
        for url in pages
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    all_posts: list[dict] = []
    for r in results:
        if isinstance(r, list):
            all_posts.extend(r)
        else:
            logger.error("Page scrape exception: {}", r)

    logger.info("Scrape job complete — {} new posts total", len(all_posts))
    return all_posts