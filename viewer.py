import concurrent.futures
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
            s = f"http://{parts[2]}:{parts[3]}@{parts[0]}:{parts[1]}"
        else:
            s = f"http://{s}"
    parsed = urlparse(s)
    if not parsed.hostname or not parsed.port:
        return None
    proxy_cfg = {
        "server": f"{parsed.scheme}://{parsed.hostname}:{parsed.port}",
        "raw_url": s,
    }
    if parsed.username:
        proxy_cfg["username"] = parsed.username
    if parsed.password:
        proxy_cfg["password"] = parsed.password
    return proxy_cfg


def test_single_proxy(proxy_cfg: dict) -> dict | None:
    url = proxy_cfg["raw_url"]
    try:
        r = requests.get(
            "https://mydot.one/favicon/favicon.ico",
            proxies={"http": url, "https": url},
            timeout=5,
            headers={"User-Agent": USER_AGENTS[0]},
        )
        if r.status_code == 200:
            return proxy_cfg
    except Exception:
        pass
    return None


def filter_working_proxies(candidates: list[dict], needed: int = 25) -> list[dict]:
    log(f"[CHECK] در حال تست سریع {len(candidates)} پراکسی روی mydot.one ...")
    working = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=30) as ex:
        futures = [ex.submit(test_single_proxy, p) for p in candidates]
        for fut in concurrent.futures.as_completed(futures):
            res = fut.result()
            if res:
                working.append(res)
                if len(working) >= needed:
                    break
    log(f"[CHECK] تعداد پراکسی سالم و سریع پیدا شده: {len(working)}")
    return working


def fetch_free_proxies(limit: int = 250) -> list[dict]:
    log("[PROXY] در حال دریافت لیست پراکسی رایگان...")
    urls = [
        "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http&timeout=4000&country=all&ssl=yes&anonymity=all",
        "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt",
        "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt",
    ]
    found = []
    seen = set()
    for u in urls:
        try:
            r = requests.get(u, timeout=15)
            if r.status_code == 200:
                for line in r.text.splitlines():
                    p = parse_proxy(line)
                    if p and p["raw_url"] not in seen:
                        seen.add(p["raw_url"])
                        found.append(p)
        except Exception as e:
            log(f"[WARN] خطا در دریافت پراکسی از {u}: {e}")
    random.shuffle(found)
    return found[:limit]


def load_proxies(cfg: dict) -> list[dict]:
    custom = []
    env_proxies = os.environ.get("PROXIES", "").strip()
    if env_proxies:
        for line in env_proxies.splitlines():
            p = parse_proxy(line)
            if p:
                custom.append(p)

    if PROXIES_FILE.exists():
        for line in PROXIES_FILE.read_text(encoding="utf-8").splitlines():
            p = parse_proxy(line)
            if p:
                custom.append(p)

    if custom:
        random.shuffle(custom)
        return custom

    if cfg.get("auto_fetch_free_proxies", True):
        candidates = fetch_free_proxies(limit=250)
        return filter_working_proxies(candidates, needed=25)

    return []


def trigger_video_play(page) -> bool:
    for sel in [
        "button[aria-label*='play' i]",
        "button[title*='play' i]",
        "[class*='play' i]",
        "video",
    ]:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=2000):
                loc.click(force=True, timeout=3000)
                break
        except Exception:
            pass

    try:
        return bool(page.evaluate("""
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
        """))
    except Exception:
        return False


def run_single_view(browser, url: str, watch_sec: int, timeout_ms: int, proxy: dict | None) -> bool:
    ctx_args = {
        "user_agent": random.choice(USER_AGENTS),
        "viewport": {"width": 1280, "height": 800},
        "ignore_https_errors": True,
    }
    if proxy:
        p_clean = {k: v for k, v in proxy.items() if k != "raw_url"}
        ctx_args["proxy"] = p_clean

    context = None
    try:
        context = browser.new_context(**ctx_args)
        page = context.new_page()
        page.set_default_timeout(timeout_ms)

        proxy_label = proxy["server"] if proxy else "DIRECT"
        log(f"[OPEN] باز کردن لینک با پراکسی {proxy_label} ...")
        page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)

        try:
            page.wait_for_selector("#app-boot", state="detached", timeout=20000)
        except PlaywrightTimeout:
            pass

        try:
            page.wait_for_selector("video", timeout=20000)
        except PlaywrightTimeout:
            log("[FAIL] تگ video لود نشد (پراکسی کند است)؛ رد شد.")
            return False

        time.sleep(1.5)
        is_playing = trigger_video_play(page)
        log(f"[PLAY] وضعیت پخش: {'در حال پخش' if is_playing else 'کلیک انجام شد'} | انتظار {watch_sec} ثانیه...")

        time.sleep(watch_sec)
        cur_time = page.evaluate("() => { const v = document.querySelector('video'); return v ? Math.round(v.currentTime) : -1; }")
        log(f"[CHECK] زمان ثبت‌شده ویدیو: {cur_time} ثانیه")

        if cur_time > 0:
            log("[OK] پخش واقعی ویدیو تأیید شد.")
            return True
        log("[FAIL] ویدیو جلو نرفت (0 ثانیه)؛ به عنوان بازدید موفق ثبت نشد.")
        return False
    except Exception as e:
        log(f"[ERR] خطا در این نوبت: {str(e)[:140]}")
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
        log("[ERR] هیچ پراکسی سالمی پیدا نشد. پراکسی اختصاصی در proxies.txt یا Secret به نام PROXIES اضافه کنید.")
        sys.exit(1)

    completed = 0
    proxy_idx = 0
    max_attempts = max(cycles * 2, len(proxies)) if cycles > 0 else 10**9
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
                    log(f"[PROGRESS] تعداد بازدید واقعی موفق: {completed}/{cycles if cycles > 0 else '∞'}")
                    if cycles == 0 or completed < cycles:
                        log(f"[WAIT] مکث {gap_sec} ثانیه‌ای...")
                        time.sleep(gap_sec)
        finally:
            browser.close()

    log(f"[DONE] پایان اجرا | مجموع پخش‌های واقعی موفق: {completed}")


if __name__ == "__main__":
    main()
