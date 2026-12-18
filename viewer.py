import base64
import concurrent.futures
import datetime
import json
import os
import platform
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import zipfile
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout

BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config.json"
V2RAY_FILE = BASE_DIR / "v2ray_links.txt"

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Linux; Android 13; SM-A135F) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Mobile Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
]

FREE_V2RAY_SOURCES = [
    "https://raw.githubusercontent.com/barry-far/V2ray-Configs/main/Sub1.txt",
    "https://raw.githubusercontent.com/barry-far/V2ray-Configs/main/Sub2.txt",
    "https://raw.githubusercontent.com/mahdibland/V2RayAggregator/master/sub/sub_merge.txt",
    "https://raw.githubusercontent.com/Epodonios/v2ray-configs/main/Splitted-By-Protocol/vless.txt",
    "https://raw.githubusercontent.com/Epodonios/v2ray-configs/main/Splitted-By-Protocol/vmess.txt",
    "https://raw.githubusercontent.com/Epodonios/v2ray-configs/main/Splitted-By-Protocol/trojan.txt",
]

FREE_PROXY_SOURCES = [
    "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http&timeout=4000&country=all&ssl=all&anonymity=all",
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt",
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt",
]


def log(msg: str) -> None:
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{now}] {msg}", flush=True)


def load_config() -> dict:
    if CONFIG_FILE.exists():
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    return {}


def b64_decode_flex(s: str) -> str:
    s = s.strip().replace("-", "+").replace("_", "/")
    pad = (-len(s)) % 4
    if pad:
        s += "=" * pad
    return base64.b64decode(s).decode("utf-8", errors="ignore")


def get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ensure_xray_binary() -> str | None:
    existing = shutil.which("xray") or shutil.which("xray-core")
    if existing:
        return existing

    cache_bin = BASE_DIR / ".xray_bin" / ("xray.exe" if os.name == "nt" else "xray")
    if cache_bin.exists():
        return str(cache_bin)

    arch = platform.machine().lower()
    if "x86_64" in arch or "amd64" in arch:
        asset_name = "Xray-linux-64.zip"
    elif "aarch64" in arch or "arm64" in arch:
        asset_name = "Xray-linux-arm64-v8a.zip"
    else:
        log(f"[WARN] معماری پشتیبانی نمی‌شود: {arch}")
        return None

    candidate_urls = [
        f"https://github.com/XTLS/Xray-core/releases/latest/download/{asset_name}",
        f"https://github.com/XTLS/Xray-core/releases/download/v1.8.24/{asset_name}",
    ]
    log("[XRAY] در حال دانلود Xray-core...")
    for dl_url in candidate_urls:
        try:
            cache_bin.parent.mkdir(parents=True, exist_ok=True)
            zip_path = cache_bin.parent / asset_name
            with requests.get(dl_url, stream=True, timeout=60) as zr:
                if zr.status_code != 200:
                    continue
                with open(zip_path, "wb") as f:
                    for chunk in zr.iter_content(chunk_size=65536):
                        if chunk:
                            f.write(chunk)

            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extract("xray", path=cache_bin.parent)

            os.chmod(cache_bin, 0o755)
            zip_path.unlink(missing_ok=True)
            log("[XRAY] Xray-core آماده شد.")
            return str(cache_bin)
        except Exception as e:
            log(f"[WARN] تلاش ناموفق برای دانلود Xray از {dl_url}: {e}")

    return None


def parse_vless_or_trojan(uri: str, protocol: str, socks_port: int) -> dict | None:
    try:
        parsed = urllib.parse.urlparse(uri.strip())
        user = urllib.parse.unquote(parsed.username or "")
        host = parsed.hostname
        port = parsed.port
        if not user or not host or not port:
            return None

        qs = urllib.parse.parse_qs(parsed.query)
        network = (qs.get("type", ["tcp"])[0] or "tcp").lower()
        security = (qs.get("security", ["none"])[0] or "none").lower()
        sni = (qs.get("sni", [qs.get("host", [host])[0]])[0] or host)
        fp = qs.get("fp", ["chrome"])[0] or "chrome"
        path = urllib.parse.unquote(qs.get("path", ["/"])[0] or "/")
        ws_host = qs.get("host", [sni])[0] or sni
        alpn_raw = qs.get("alpn", [""])[0]
        alpn = [x.strip() for x in alpn_raw.split(",") if x.strip()] if alpn_raw else None

        if protocol == "vless":
            user_obj = {"id": user, "encryption": "none"}
            flow = qs.get("flow", [""])[0]
            if flow:
                user_obj["flow"] = flow
            outbound = {
                "protocol": "vless",
                "settings": {"vnext": [{"address": host, "port": int(port), "users": [user_obj]}]},
                "streamSettings": {"network": network, "security": security},
            }
        else:
            outbound = {
                "protocol": "trojan",
                "settings": {"servers": [{"address": host, "port": int(port), "password": user}]},
                "streamSettings": {"network": network, "security": security if security != "none" else "tls"},
            }

        st = outbound["streamSettings"]
        if st["security"] == "tls":
            tls_cfg = {"serverName": sni, "allowInsecure": True, "fingerprint": fp}
            if alpn:
                tls_cfg["alpn"] = alpn
            st["tlsSettings"] = tls_cfg
        elif st["security"] == "reality":
            pbk = qs.get("pbk", [""])[0]
            if not pbk:
                return None
            st["realitySettings"] = {
                "serverName": sni,
                "fingerprint": fp,
                "publicKey": pbk,
                "shortId": qs.get("sid", [""])[0],
                "spiderX": qs.get("spx", ["/"])[0],
            }

        if network == "ws":
            st["wsSettings"] = {"path": path, "headers": {"Host": ws_host}}
        elif network == "grpc":
            svc = qs.get("serviceName", [""])[0]
            st["grpcSettings"] = {"serviceName": svc}

        return {
            "log": {"loglevel": "none"},
            "inbounds": [{"listen": "127.0.0.1", "port": socks_port, "protocol": "socks", "settings": {"udp": True}}],
            "outbounds": [outbound, {"protocol": "freedom", "tag": "direct"}],
        }
    except Exception:
        return None


def parse_vmess(uri: str, socks_port: int) -> dict | None:
    try:
        raw_b64 = uri.strip()[8:]
        data = json.loads(b64_decode_flex(raw_b64))
        host = str(data.get("add") or "").strip()
        port = int(data.get("port") or 0)
        uid = str(data.get("id") or "").strip()
        if not host or not port or not uid:
            return None

        aid = int(data.get("aid") or 0)
        scy = str(data.get("scy") or "auto")
        net = str(data.get("net") or "tcp").lower()
        tls = str(data.get("tls") or "").lower()
        sni = str(data.get("sni") or data.get("host") or host).strip()
        path = str(data.get("path") or "/").strip() or "/"
        ws_host = str(data.get("host") or sni).strip()

        outbound = {
            "protocol": "vmess",
            "settings": {
                "vnext": [{
                    "address": host,
                    "port": port,
                    "users": [{"id": uid, "alterId": aid, "security": scy}],
                }]
            },
            "streamSettings": {
                "network": net,
                "security": "tls" if tls == "tls" else "none",
            },
        }
        if tls == "tls":
            outbound["streamSettings"]["tlsSettings"] = {
                "serverName": sni,
                "allowInsecure": True,
                "fingerprint": "chrome",
            }
        if net == "ws":
            outbound["streamSettings"]["wsSettings"] = {
                "path": path,
                "headers": {"Host": ws_host},
            }

        return {
            "log": {"loglevel": "none"},
            "inbounds": [{"listen": "127.0.0.1", "port": socks_port, "protocol": "socks", "settings": {"udp": True}}],
            "outbounds": [outbound, {"protocol": "freedom", "tag": "direct"}],
        }
    except Exception:
        return None


def parse_ss(uri: str, socks_port: int) -> dict | None:
    try:
        body = uri.strip()[5:]
        if "#" in body:
            body = body.split("#", 1)[0]
        if "?" in body:
            body = body.split("?", 1)[0]
        if "@" not in body:
            body = b64_decode_flex(body)
        userinfo, hostport = body.rsplit("@", 1)
        if ":" not in userinfo:
            userinfo = b64_decode_flex(userinfo)
        method, password = userinfo.split(":", 1)
        host, port_s = hostport.rsplit(":", 1)
        port = int(port_s)
        return {
            "log": {"loglevel": "none"},
            "inbounds": [{"listen": "127.0.0.1", "port": socks_port, "protocol": "socks", "settings": {"udp": True}}],
            "outbounds": [{
                "protocol": "shadowsocks",
                "settings": {
                    "servers": [{"address": host, "port": port, "method": method, "password": password}]
                },
            }],
        }
    except Exception:
        return None


def build_xray_config(uri: str, socks_port: int) -> dict | None:
    low = uri.strip().lower()
    if low.startswith("vless://"):
        return parse_vless_or_trojan(uri, "vless", socks_port)
    if low.startswith("trojan://"):
        return parse_vless_or_trojan(uri, "trojan", socks_port)
    if low.startswith("vmess://"):
        return parse_vmess(uri, socks_port)
    if low.startswith("ss://"):
        return parse_ss(uri, socks_port)
    return None


def extract_uris_from_text(text: str) -> list[str]:
    t = text.strip()
    if t and not any(p in t for p in ("vmess://", "vless://", "trojan://", "ss://")):
        try:
            decoded = b64_decode_flex(re.sub(r"\s+", "", t))
            if any(p in decoded for p in ("vmess://", "vless://", "trojan://", "ss://")):
                t = decoded
        except Exception:
            pass

    uris = []
    for line in t.splitlines():
        line = line.strip()
        if line.lower().startswith(("vmess://", "vless://", "trojan://", "ss://")):
            uris.append(line)
    return uris


def describe_uri(uri: str) -> str:
    scheme = uri.split("://", 1)[0].lower()
    remark = ""
    if "#" in uri:
        remark = urllib.parse.unquote(uri.split("#", 1)[1]).strip()[:25]
    return f"{scheme}" + (f" ({remark})" if remark else "")


def collect_v2ray_uris(limit: int = 500) -> list[str]:
    custom_raw = []
    env_links = os.environ.get("V2RAY_LINKS", "").strip()
    if env_links:
        custom_raw.append(env_links)
    if V2RAY_FILE.exists():
        custom_raw.append(V2RAY_FILE.read_text(encoding="utf-8"))

    uris = []
    seen = set()
    for block in custom_raw:
        for line in block.splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            if s.startswith(("http://", "https://")):
                try:
                    r = requests.get(s, timeout=15)
                    if r.status_code == 200:
                        for u in extract_uris_from_text(r.text):
                            if u not in seen:
                                seen.add(u)
                                uris.append(u)
                except Exception as e:
                    log(f"[WARN] خطا در دریافت ساب {s}: {e}")
            else:
                for u in extract_uris_from_text(s):
                    if u not in seen:
                        seen.add(u)
                        uris.append(u)

    if uris:
        random.shuffle(uris)
        return uris[:limit]

    log("[V2RAY] در حال دریافت کانفیگ‌های رایگان V2Ray/Xray...")
    for src in FREE_V2RAY_SOURCES:
        try:
            r = requests.get(src, timeout=15)
            if r.status_code == 200:
                for u in extract_uris_from_text(r.text):
                    if u not in seen:
                        seen.add(u)
                        uris.append(u)
        except Exception as e:
            log(f"[WARN] خطا در منبع {src}: {e}")

    random.shuffle(uris)
    log(f"[V2RAY] تعداد {len(uris[:limit])} کانفیگ خام جمع‌آوری شد.")
    return uris[:limit]


def start_xray_process(xray_bin: str, uri: str, tmp_dir: Path, tag: str):
    port = get_free_port()
    cfg_dict = build_xray_config(uri, port)
    if not cfg_dict:
        return None
    cfg_path = tmp_dir / f"xray_{tag}_{port}.json"
    cfg_path.write_text(json.dumps(cfg_dict), encoding="utf-8")
    proc = subprocess.Popen(
        [xray_bin, "run", "-c", str(cfg_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(0.35)
    if proc.poll() is not None:
        return None
    return {"proc": proc, "port": port, "server": f"socks5://127.0.0.1:{port}", "uri": uri, "cfg_path": cfg_path}


def stop_xray_process(node: dict | None) -> None:
    if not node:
        return
    proc = node.get("proc")
    if proc and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    cfg_path = node.get("cfg_path")
    if cfg_path:
        try:
            Path(cfg_path).unlink(missing_ok=True)
        except Exception:
            pass


def check_uri_works(xray_bin: str, uri: str, tmp_dir: Path, idx: int) -> str | None:
    node = start_xray_process(xray_bin, uri, tmp_dir, f"chk_{idx}")
    if not node:
        return None
    proxy_url = node["server"]
    ok = False
    try:
        r = requests.get(
            "https://mydot.one/favicon/favicon.ico",
            proxies={"http": proxy_url, "https": proxy_url},
            timeout=5,
            headers={"User-Agent": USER_AGENTS[0]},
        )
        if r.status_code == 200 and r.elapsed.total_seconds() <= 4.5:
            ok = True
    except Exception:
        ok = False
    finally:
        stop_xray_process(node)
    return uri if ok else None


def build_fresh_uri_pool(xray_bin: str, uris: list[str], tmp_dir: Path, needed: int = 50) -> list[str]:
    if not xray_bin or not uris:
        return []
    log(f"[TEST] در حال تست سریع {len(uris)} کانفیگ V2Ray ...")
    healthy = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=25) as ex:
        futures = [ex.submit(check_uri_works, xray_bin, u, tmp_dir, i) for i, u in enumerate(uris)]
        for fut in concurrent.futures.as_completed(futures):
            res = fut.result()
            if res:
                healthy.append(res)
                if len(healthy) >= needed:
                    break
    random.shuffle(healthy)
    log(f"[TEST] تعداد {len(healthy)} کانفیگ V2Ray سالم آماده شد.")
    return healthy


def fetch_fallback_proxies(limit: int = 40) -> list[str]:
    log("[PROXY] در حال دریافت پراکسی‌های جایگزین...")
    found = []
    seen = set()
    for src in FREE_PROXY_SOURCES:
        try:
            r = requests.get(src, timeout=15)
            if r.status_code == 200:
                for line in r.text.splitlines():
                    s = line.strip()
                    if s and ":" in s and not s.startswith("#"):
                        u = s if "://" in s else f"http://{s}"
                        if u not in seen:
                            seen.add(u)
                            found.append(u)
        except Exception:
            pass
    random.shuffle(found)
    return found[:limit]


def open_profile_once(browser, proxy_server: str, label: str, url: str, stay_sec: int, timeout_ms: int) -> bool:
    context = None
    try:
        context = browser.new_context(
            user_agent=random.choice(USER_AGENTS),
            viewport={"width": 1280, "height": 800},
            ignore_https_errors=True,
            proxy={"server": proxy_server},
        )
        page = context.new_page()
        page.set_default_timeout(timeout_ms)

        log(f"[OPEN] باز کردن پروفایل با {label} ...")
        page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)

        try:
            page.wait_for_selector("#app-boot", state="detached", timeout=12000)
        except PlaywrightTimeout:
            pass

        if stay_sec > 0:
            time.sleep(stay_sec)

        log("[OK] پروفایل با موفقیت باز شد.")
        return True
    except Exception as e:
        log(f"[ERR] خطا با {label}: {str(e)[:140]}")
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
        log("[ERR] لینک پروفایل در config.json مشخص نشده است.")
        sys.exit(1)

    stay_sec = int(cfg.get("stay_seconds", 3))
    gap_sec = int(cfg.get("gap_seconds", 5))
    cycles = int(os.environ.get("OVERRIDE_CYCLES") or cfg.get("cycles_per_run", 25))
    timeout_ms = int(cfg.get("page_timeout_ms", 20000))
    pool_target = int(cfg.get("pool_target", 50))
    fetch_limit = int(cfg.get("fetch_limit", 500))

    completed = 0
    consecutive_fails = 0
    max_consecutive_fails = 30

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        xray_bin = ensure_xray_binary()
        uris = collect_v2ray_uris(limit=fetch_limit)
        v2ray_pool = build_fresh_uri_pool(xray_bin, uris, tmp_dir, needed=pool_target) if xray_bin else []
        proxy_pool = fetch_fallback_proxies(limit=50) if not v2ray_pool else []

        if not v2ray_pool and not proxy_pool:
            log("[ERR] هیچ کانفیگ V2Ray یا پراکسی فعالی پیدا نشد.")
            sys.exit(1)

        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
            try:
                while cycles == 0 or completed < cycles:
                    if consecutive_fails >= max_consecutive_fails:
                        log("[STOP] خطاهای پیاپی زیاد شد؛ پایان امن اجرا.")
                        break

                    ok = False
                    if v2ray_pool:
                        current_uri = v2ray_pool.pop()
                        node = start_xray_process(xray_bin, current_uri, tmp_dir, "run")
                        if node:
                            try:
                                ok = open_profile_once(
                                    browser,
                                    node["server"],
                                    f"V2Ray {describe_uri(current_uri)}",
                                    url,
                                    stay_sec,
                                    timeout_ms,
                                )
                            finally:
                                stop_xray_process(node)
                    elif proxy_pool:
                        current_proxy = proxy_pool.pop()
                        ok = open_profile_once(browser, current_proxy, f"Proxy {current_proxy}", url, stay_sec, timeout_ms)
                    else:
                        break

                    if ok:
                        consecutive_fails = 0
                        completed += 1
                        log(f"[PROGRESS] تعداد باز شدن موفق: {completed}/{cycles if cycles > 0 else '∞'}")
                        if cycles == 0 or completed < cycles:
                            log(f"[WAIT] مکث {gap_sec} ثانیه‌ای...")
                            time.sleep(gap_sec)
                    else:
                        consecutive_fails += 1
            finally:
                browser.close()

    log(f"[DONE] پایان اجرا | مجموع باز شدن‌های موفق: {completed}")


if __name__ == "__main__":
    main()
