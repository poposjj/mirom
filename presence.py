"""Optional desktop presence. No account, hardware fingerprint or download data."""
import json
import re
import secrets
import threading
from urllib.request import Request, build_opener, HTTPRedirectHandler

from catalog import read_json, save_json

# 在线状态同步声明 / Optional presence reporting (4.0.2)
# 交互安装时「同步在线状态」默认勾选，可取消。安装仅记录当前用户的选择，不联网。
# 首次正常启动按安装选择执行，不弹窗。无有效记录不发送，设置页可随时关闭。
# Presence.read_key/start 核对本地授权版本和下方地址。submit 只发送 key、run、event。
# key 是可关联多次启动的随机写入凭据，run 每次启动同步时生成。服务端可见连接 IP
# 和请求时间。关闭后停止定时报到并请求删除，网络故障可能导致删除未送达。
# Data flow and limits: PRIVACY.md. Offline checks: python tests/test_presence.py
# The visible installer option is preselected. Silent setup does not change the preference.
# The service sees the connection IP and can link sessions by installation.
# Client tests cover the requests sent, not the operator's handling of data on the server.
ENDPOINT = "https://whitebear-presence.poposjj.chatgpt.site/v1/presence"
INTERVAL = 60
CONSENT = 1


def save_enabled(path, key):
    save_json(path, dict(enabled=True, consent=CONSENT, endpoint=ENDPOINT, key=key))


def record_setup_choice(folder, enabled):
    """Persist an interactive installation choice. Never start a network worker here."""
    path = folder / "presence.json"
    if enabled is False:
        save_json(path, {"enabled": False})
    elif enabled is True and not path.exists():
        # Retain existing IDs, explicit opt-outs and fail-closed decisions on reinstall.
        save_enabled(path, secrets.token_hex(32))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def submit(key, run, event):
    body = json.dumps(dict(key=key, run=run, event=event)).encode("ascii")
    req = Request(ENDPOINT, data=body, headers={
        "Content-Type": "application/json", "User-Agent": "WhiteBear-Presence/1",
        "Cache-Control": "no-store",
    })
    # Do not send a write key to a redirected host. Keep system proxy and TLS defaults.
    with build_opener(NoRedirect()).open(req, timeout=5) as res:
        if res.status != 200 or res.headers.get_content_type() != "application/json":
            raise ValueError("unexpected response")
        payload = json.loads(res.read(1024))
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise ValueError("unexpected response")
    return payload


class Presence:
    """Serialize heartbeats and the final close/erase. Network waits never block Qt."""
    def __init__(self, folder, notify, *, snapshot=False, transport=None, interval=INTERVAL):
        self.file = folder / "presence.json"
        self.notify = notify
        self.snapshot = snapshot
        self.transport = transport or submit
        self.interval = interval
        self.thread = None
        self.stop = threading.Event()
        self.erase = False
        self.local_error = False
        self.generation = 0
        self._key = self.read_key()
        self.status = "等待连接" if self.enabled else "未开启"

    @property
    def enabled(self):
        return bool(self._key)

    def read_key(self):
        if not self.snapshot:
            data = read_json(self.file, {})
            if (isinstance(data, dict) and type(data.get("consent")) is int and data["consent"] == CONSENT
                    and data.get("endpoint") == ENDPOINT and data.get("enabled") is True
                    and isinstance(data.get("key"), str) and re.fullmatch("[a-f0-9]{64}", data["key"])):
                return data["key"]
        return ""

    def start(self):
        if not self.enabled or self.thread is not None or self.snapshot:
            return
        self.generation += 1
        self.stop = threading.Event()
        self.erase = False
        self.local_error = False
        self.thread = threading.Thread(target=self._loop, args=(
            self._key, secrets.token_hex(16), self.generation), name="whitebear-presence", daemon=True)
        self.thread.start()

    def change(self, enabled):
        if self.snapshot or type(enabled) is not bool or enabled == self.enabled:
            return
        if enabled:
            if self.thread and self.thread.is_alive():
                raise ValueError("正在移除旧记录，请稍后开启")
            key = self.read_key() or secrets.token_hex(32)
            save_enabled(self.file, key)
            self._key, self.thread, self.status = key, None, "正在连接"
            self.start()
        else:
            self._key = ""
            self.status = "已关闭，正在请求移除记录"
            self.erase = True
            self.stop.set()
            try:
                save_json(self.file, {"enabled": False})
            except OSError:
                # If replacing the file fails, still try to revoke the existing authorization.
                try:
                    self.file.unlink(missing_ok=True)
                except OSError:
                    self.local_error = True
                    self.status = "本次已停用，未能清除本机授权，请检查设置目录权限"
                    raise

    def _loop(self, key, run, generation):
        while not self.stop.is_set():
            if self.read_key() != key:
                if self.erase:
                    break
                self.notify((generation, "revoked", "本机授权已变更，已停止同步"))
                return
            try:
                data = self.transport(key, run, "online")
                name = data.get("name")
                if not isinstance(name, str) or not re.fullmatch("白熊 [0-9A-F]{4}-[0-9A-F]{6}", name):
                    raise ValueError("unexpected name")
                status = name + (" · 已同步" if data.get("ipAvailable") else " · 已同步状态，公网 IP 不可用")
            except Exception:
                status = "暂时无法连接，稍后自动重试"
            # Another window may have revoked consent while this request was in flight.
            if self.read_key() != key and not self.erase:
                try:
                    self.transport(key, run, "erase")
                except Exception:
                    pass
                self.notify((generation, "revoked", "本机授权已变更，已停止同步"))
                return
            if not self.stop.is_set():
                self.notify((generation, "active", status))
            self.stop.wait(self.interval)
        event = "erase" if self.erase else "close"
        try:
            self.transport(key, run, event)
            status = "已关闭，已移除云端记录"
        except Exception:
            status = "已关闭，暂时无法移除记录，24 小时后不再显示"
        if event == "erase":
            self.notify((generation, "removed", status))

    def accept(self, message):
        generation, event, text = message
        if generation != self.generation or (event == "active" and not self.enabled):
            return
        if event == "revoked":
            self._key = ""
        if not self.local_error:
            self.status = text

    def close(self):
        self.stop.set()

    def finish(self):
        self.close()
        if self.thread:
            self.thread.join(timeout=0.6)
