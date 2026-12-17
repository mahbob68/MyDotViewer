import datetime
import json
import os
import random
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import requests
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout

BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config.json"
PROXIES_FILE = BASE_DIR / "proxies.txt"

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Linux; Android 13; SM-A135F) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Mobile Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
]


def log(msg: str) -> None:
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{now}] {msg}", flush=True)


def load_config() -> dict:
    if CONFIG_FILE.exists():
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    return {}


def parse_proxy(raw: str) -> dict | None:
    s = raw.strip()
    if not s or s.startswith("#"):
        return None
    if "://" not in s:
        parts = s.split(":")
        if len(parts) == 4:
            # host:port:user:pass
            s = f"http://{parts[2]}:{parts[3]}@{parts[0]}:{parts[1]}"
        else:
            s = f"http://{s}"
    parsed = urlparse(s)
    if not parsed.hostname or not parsed.port:
        return None
    proxy_cfg = {"server": f"{parsed.scheme}://{parsed.hostname}:{parsed.port}"}
    if parsed.username:
        proxy_cfg["username"] = parsed.username
    if parsed.password:
        proxy_cfg["password"] = parsed.password
    return proxy_cfg


def fetch_free_proxies(limit: int = 40) -> list[dict]:
    log("[PROXY] در حال دریافت لیست پراکسی رایگان...")
    urls = [
        "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http&timeout=5000&country=all&ssl=all&anonymity=all",
        "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt",
    ]
    found = []
    for u in urls:
        try:
            r = requests.get(u, timeout=15)
            if r.status_code == 200:
                for line in r.text.splitlines():
                    p = parse_proxy(line)
                    if p:
                        found.append(p)
        except Exception as e:
            log(f"[WARN] خطا در دریافت پراکسی از {u}: {e}")
    random.shuffle(found)
    log(f"[PROXY] تعداد {len(found[:limit])} پراکسی آماده شد.")
    return found[:limit]


def load_proxies(cfg: dict) -> list[dict]:
    proxies = []
    env_proxies = os.environ.get("PROXIES", "").strip()
    if env_proxies:
        for line in env_proxies.splitlines():
            p = parse_proxy(line)
            if p:
                proxies.append(p)

    if PROXIES_FILE.exists():
        for line in PROXIES_FILE.read_text(encoding="utf-8").splitlines():
            p = parse_proxy(line)
            if p:
                proxies.append(p)

    if not proxies and cfg.get("auto_fetch_free_proxies", True):
        proxies = fetch_free_proxies()

    random.shuffle(proxies)
    return proxies


def trigger_video_play(page) -> bool:
    # ۱. تلاش برای کلیک روی دکمه‌های رایج Play
    play_selectors = [
        "button[aria-label*='play' i]",
        "button[title*='play' i]",
        "[class*='play-button' i]",
        "[class*='playBtn' i]",
        "[class*='play_btn' i]",
        "video",
    ]
    for sel in play_selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=2000):
                loc.click(force=True, timeout=3000)
                break
        except Exception:
            pass

    # ۲. اطمینان از پخش ویدیو از طریق جاوااسکریپت
    try:
        played = page.evaluate("""
            async () => {
                const v = document.querySelector('video');
                if (!v) return false;
                v.muted = true;
                try {
                    await v.play();
                    return !v.paused;
                } catch (e) {
                    v.click();
                    return !v.paused;
                }
            }
        """)
        return bool(played)
    except Exception:
        return False


def run_single_view(browser, url: str, watch_sec: int, timeout_ms: int, proxy: dict | None) -> bool:
    ctx_args = {
        "user_agent": random.choice(USER_AGENTS),
        "viewport": {"width": 1280, "height": 800},
        "ignore_https_errors": True,
    }
    if proxy:
        ctx_args["proxy"] = proxy

    context = None
    try:
        context = browser.new_context(**ctx_args)
        page = context.new_page()
        page.set_default_timeout(timeout_ms)

        proxy_label = proxy["server"] if proxy else "DIRECT"
        log(f"[OPEN] باز کردن لینک با پراکسی {proxy_label} ...")
        page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)

        # صبر برای تمام شدن لودینگ اولیه React (#app-boot)
        try:
            page.wait_for_selector("#app-boot", state="detached", timeout=15000)
        except PlaywrightTimeout:
            pass

        # صبر برای لود شدن پلیر ویدیو
        try:
            page.wait_for_selector("video", timeout=15000)
        except PlaywrightTimeout:
            log("[WARN] تگ video سریع پیدا نشد؛ تلاش برای ادامه...")

        time.sleep(1.5)
        is_playing = trigger_video_play(page)
        log(f"[PLAY] وضعیت پخش: {'در حال پخش' if is_playing else 'کلیک انجام شد'} | انتظار به مدت {watch_sec} ثانیه...")

        time.sleep(watch_sec)
        cur_time = page.evaluate("() => { const v = document.querySelector('video'); return v ? Math.round(v.currentTime) : -1; }")
        log(f"[OK] تماشا تمام شد | زمان ثبت‌شده ویدیو: {cur_time} ثانیه")
        return True
    except Exception as e:
        log(f"[ERR] خطا در این نوبت (احتمالاً پراکسی کند یا قطع است): {str(e)[:140]}")
        return False
    finally:
        if context:
            try:
                context.close()
            except Exception:
                pass


def main() -> None:
    cfg = load_config()
    url = os.environ.get("OVERRIDE_URL", "").strip() or cfg.get("url", "").strip()
    if not url:
        log("[ERR] لینک هدف در config.json مشخص نشده است.")
        sys.exit(1)

    watch_sec = int(cfg.get("watch_seconds", 25))
    gap_sec = int(cfg.get("gap_seconds", 5))
    cycles = int(os.environ.get("OVERRIDE_CYCLES") or cfg.get("cycles_per_run", 15))
    timeout_ms = int(cfg.get("page_timeout_ms", 30000))
    fallback_direct = bool(cfg.get("fallback_direct_if_no_proxy", False))

    proxies = load_proxies(cfg)
    if not proxies and not fallback_direct:
        log("[ERR] هیچ پراکسی در دسترس نیست. لطفاً در proxies.txt یا Secret به نام PROXIES اضافه کنید.")
        sys.exit(1)

    completed = 0
    proxy_idx = 0
    max_attempts = max(cycles * 4, 30) if cycles > 0 else 10**9
    attempts = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--autoplay-policy=no-user-gesture-required"],
        )
        try:
            while (cycles == 0 or completed < cycles) and attempts < max_attempts:
                attempts += 1
                proxy = proxies[proxy_idx % len(proxies)] if proxies else None
                proxy_idx += 1

                ok = run_single_view(browser, url, watch_sec, timeout_ms, proxy)
                if ok:
                    completed += 1
                    log(f"[PROGRESS] تعداد بازدید موفق تا اینجا: {completed}/{cycles if cycles > 0 else '∞'}")
                    if cycles == 0 or completed < cycles:
                        log(f"[WAIT] مکث {gap_sec} ثانیه‌ای قبل از باز کردن مجدد...")
                        time.sleep(gap_sec)
        finally:
            browser.close()

    log(f"[DONE] پایان اجرا | مجموع نوبت‌های موفق: {completed}")


if __name__ == "__main__":
    main()
