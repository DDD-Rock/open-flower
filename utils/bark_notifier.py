"""客户端直推 Bark 通知工具（不依赖监控服务器转发）。"""

from __future__ import annotations

import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Optional, Tuple

try:
    import certifi
except ImportError:
    certifi = None


DEFAULT_BARK_SERVER_URL = "http://106.52.208.129:29687"
DEFAULT_BARK_GROUP = "AutoBuff"
_INVISIBLE_CHARS_RE = re.compile(r"[\s\u200b-\u200f\u202a-\u202e\u2060\ufeff]+")


def _clean_text(value: str) -> str:
    return _INVISIBLE_CHARS_RE.sub("", str(value or ""))


def normalize_bark_server_url(raw_url: str) -> str:
    text = _clean_text(raw_url).rstrip("/")
    if not text:
        return DEFAULT_BARK_SERVER_URL
    lower = text.lower()
    if lower.startswith("http://"):
        return "http://" + text[7:]
    if lower.startswith("https://"):
        return "https://" + text[8:]
    if "://" not in text:
        return "http://" + text
    return text


def parse_bark_input(
    raw_value: str,
    default_server_url: str = DEFAULT_BARK_SERVER_URL,
) -> Tuple[str, str]:
    """解析用户输入：支持直接填 DeviceKey，或粘贴完整的 Bark 推送地址。

    返回 ``(server_url, device_key)``。
    """
    text = _clean_text(raw_value)
    fallback_server = normalize_bark_server_url(default_server_url)
    if not text:
        return fallback_server, ""

    lower = text.lower()
    if lower.startswith("http://") or lower.startswith("https://"):
        normalized_url = ("https://" + text[8:]) if lower.startswith("https://") else ("http://" + text[7:])
        parsed = urllib.parse.urlsplit(normalized_url)
        if parsed.scheme and parsed.netloc:
            segments = [part for part in parsed.path.split("/") if part]
            if segments:
                device_key = segments[0]
                server_url = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
                return server_url, device_key
        return fallback_server, ""

    return fallback_server, text.strip("/")


def build_verification_bark_body(kind: str) -> str:
    text = str(kind or "").strip()
    if "符文" in text and "／" not in text:
        return "出现紫色符文诅咒，请尽快解除！"
    if "输入答案" in text:
        return "出现输入答案测谎验证，脚本已停止，请立即处理！"
    if "鼠标" in text or "透明" in text:
        return "出现鼠标跟随／透明图形测谎验证，脚本已停止，请立即处理！"
    if text:
        return f"检测到测谎验证（{text}），脚本已停止，请立即处理！"
    return "检测到测谎验证，脚本已停止，请立即处理！"


def send_bark_push(
    device_key: str,
    body: str,
    *,
    server_url: str = DEFAULT_BARK_SERVER_URL,
    title: Optional[str] = None,
    group: str = DEFAULT_BARK_GROUP,
    level: str = "critical",
    volume: Optional[int] = 10,
    timeout: float = 8.0,
) -> Tuple[bool, str]:
    """同步向 Bark 服务器发送一条 JSON 推送。"""
    resolved_server, resolved_key = parse_bark_input(device_key, server_url)
    if not resolved_key:
        return False, "未配置 Bark DeviceKey"
    if not (
        resolved_server.startswith("http://")
        or resolved_server.startswith("https://")
    ):
        return False, "Bark 服务器地址必须以 http:// 或 https:// 开头"

    payload = {
        "device_key": resolved_key,
        "title": title or time.strftime("%Y-%m-%d %H:%M:%S"),
        "body": str(body or ""),
        "group": group,
        "level": level,
    }
    if volume is not None:
        payload["volume"] = max(0, min(10, int(volume)))

    endpoint = f"{resolved_server}/push"
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    ssl_context = (
        ssl.create_default_context(cafile=certifi.where())
        if certifi is not None and endpoint.startswith("https://")
        else None
    )
    try:
        with urllib.request.urlopen(
            request, timeout=timeout, context=ssl_context
        ) as response:
            status = getattr(response, "status", 200)
            raw = response.read(16 * 1024).decode("utf-8", errors="replace")
            if status < 200 or status >= 300:
                return False, f"Bark 返回 HTTP {status}"
            if raw:
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError:
                    data = None
                if isinstance(data, dict):
                    code = data.get("code", 200)
                    if code not in (0, 200):
                        msg = data.get("message") or str(code)
                        return False, f"Bark 拒绝推送：{msg}"
            return True, "Bark 推送成功"
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            body_text = error.read(4096).decode("utf-8", errors="replace")
            parsed = json.loads(body_text)
            if isinstance(parsed, dict) and parsed.get("message"):
                detail = f"：{parsed['message']}"
        except Exception:
            pass
        return False, f"Bark 返回 HTTP {error.code}{detail}"
    except Exception as error:
        return False, f"Bark 请求失败：{error}"


def send_bark_push_async(
    device_key: str,
    body: str,
    *,
    server_url: str = DEFAULT_BARK_SERVER_URL,
    title: Optional[str] = None,
    group: str = DEFAULT_BARK_GROUP,
    level: str = "critical",
    volume: Optional[int] = 10,
    on_done: Optional[Callable[[bool, str], None]] = None,
):
    """在后台守护线程发送 Bark 推送，避免阻塞界面。"""

    def _run():
        ok, message = send_bark_push(
            device_key,
            body,
            server_url=server_url,
            title=title,
            group=group,
            level=level,
            volume=volume,
        )
        if on_done is not None:
            try:
                on_done(ok, message)
            except Exception:
                pass

    thread = threading.Thread(target=_run, name="bark-direct-push", daemon=True)
    thread.start()
    return thread
