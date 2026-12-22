"""白熊下载器 4 桌面入口。本机 HTTP 服务只提供静态资源，操作通过窗口专属的 Qt 通道传递。"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import mirom as M
import vendors
import feeds
from transfers import TransferPool
from presence import Presence, record_setup_choice
from catalog import Catalog, INDEX, SITE, read_json, save_json
from PySide6.QtCore import QCoreApplication, QFile, QObject, QStandardPaths, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import QApplication, QMainWindow, QFileDialog
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
SYNC_MS = 30 * 60 * 1000
CONTACT_QQ = "2170209550"
DISPLAY_VERSION = M.VERSION + (f" Beta {M.BETA_NUMBER}" if M.BETA_NUMBER else "")

# 只给界面发送分组和名称。由本地配置决定系统浏览器可打开的站点。
REFERENCES = {
    "小米 / REDMI / POCO": {
        "XiaomiROM": SITE + INDEX,
    },
    "一加 / OPPO / 真我": {
        "欧加真 ROM": vendors.YUN + vendors.PLUS["oneplus"] + "/",
        "oplusrom": "https://github.com/chlink2025/oplusrom",
        "Realme Firmware": feeds.STOCK,
    },
    "vivo / iQOO": {
        "vivo 官网": "https://www.vivo.com/in/support/system-update",
        "iQOO 官网": "https://www.iqoo.com/in/support/system-update",
        "vivo OTA": feeds.VIVO,
        "Vivo Firmware": "https://" + vendors.ARCHIVE["vivo"] + "/",
    },
    "华为 / 荣耀": {
        "鸿蒙组件清单": feeds.HUAWEI.replace("gist.githubusercontent.com", "gist.github.com").removesuffix("/raw"),
        "荣耀 CDN 清单示例": feeds.manifest("857238"),
        "Huawei Stock ROM": "https://" + vendors.ARCHIVE["huawei"] + "/",
    },
}


WINDOW_TITLE = f"白熊下载器  {DISPLAY_VERSION}  ·  作者QQ:{CONTACT_QQ}(周六、日上线)"


class Assets(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get("Host") != self.server.base or self.path not in self.server.files:
            return self.send_error(404)
        mime, data = self.server.files[self.path]
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "font-src 'self'; img-src 'self'; connect-src 'none'; frame-ancestors 'none'; "
                         "form-action 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)


def serve():
    channel = QFile(":/qtwebchannel/qwebchannel.js")
    if not channel.open(QFile.ReadOnly):
        raise RuntimeError("缺少 Qt WebChannel 组件")
    files = {
        "/": ("text/html;charset=utf-8", (WEB / "index.html").read_bytes()),
        "/queue.js": ("text/javascript;charset=utf-8", (WEB / "queue.js").read_bytes()),
        "/app.js": ("text/javascript;charset=utf-8", (WEB / "app.js").read_bytes()),
        "/brands.js": ("text/javascript;charset=utf-8", (WEB / "brands.js").read_bytes()),
        "/brands.css": ("text/css;charset=utf-8", (WEB / "brands.css").read_bytes()),
        "/app.css": ("text/css;charset=utf-8", (WEB / "app.css").read_bytes()),
        "/qt.js": ("text/javascript;charset=utf-8", bytes(channel.readAll())),
        "/xiaomi.png": ("image/png", (ROOT / "assets/xiaomi.png").read_bytes()),
    }
    files["/fonts/flags.woff2"] = ("font/woff2", (WEB / "fonts/flags.woff2").read_bytes())
    for image in ("alipay.jpg", "wechat.jpg"):
        files["/donate/" + image] = ("image/jpeg", (WEB / "donate" / image).read_bytes())
    for font in ("inter-frozen-medium.otf", "source-han-sans-cn-medium.otf"):
        files["/fonts/" + font] = ("font/otf", (WEB / "fonts" / font).read_bytes())
    server = ThreadingHTTPServer(("127.0.0.1", 0), Assets)
    server.files = files
    server.base = "127.0.0.1:%d" % server.server_port
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
    return server


class LocalOnly(QWebEngineUrlRequestInterceptor):
    def __init__(self, server, parent):
        super().__init__(parent)
        self.allowed = {"http://" + server.base + path for path in server.files}

    def interceptRequest(self, info):
        if info.requestUrl().toString() not in self.allowed or info.requestMethod() != b"GET":
            info.block(True)


def downloads_dir():
    return QStandardPaths.writableLocation(QStandardPaths.DownloadLocation) or str(Path.home() / "Downloads")


def favorite_info(device, brand):
    aliases = device.get("aliases")
    return dict(name=device["name"], brand=brand,
                display=device.get("display") if isinstance(device.get("display"), str) else "",
                aliases=[s for s in aliases if isinstance(s, str)] if isinstance(aliases, list) else [])


def load_preferences(path):
    data = read_json(path, {})
    if not isinstance(data, dict):
        data = {}
    favorites = data.get("favorites")
    favorites = list(dict.fromkeys(s for s in favorites if isinstance(s, str) and s)) if isinstance(favorites, list) else []
    saved = data.get("favorite_info")
    info = {}
    if isinstance(saved, dict):
        for code in favorites:
            entry = saved.get(code)
            if (isinstance(entry, dict) and isinstance(entry.get("name"), str)
                    and isinstance(entry.get("brand"), str) and entry["brand"] in vendors.BRANDS):
                info[code] = favorite_info(entry, entry["brand"])
    directory = data.get("folder")
    limit = data.get("limit")
    return dict(folder=directory if isinstance(directory, str) and os.path.isabs(directory) else downloads_dir(),
                limit=limit if type(limit) in (int, float) and 0 <= limit <= 10000 else 0,
                favorites=favorites, favorite_info=info, brand_guide_seen=data.get("brand_guide_seen") is True,
                last=str(data.get("last", "")),
                last_by_brand={k:v for k,v in data["last_by_brand"].items()
                               if k in vendors.BRANDS and isinstance(v,str)}
                if isinstance(data.get("last_by_brand"),dict) else {})


def daemon(fn):
    threading.Thread(target=fn, daemon=True).start()


@dataclass
class Download:
    id: str
    row: dict
    page: str
    title: str
    folder: str
    group: str
    position: int
    engine: object = None
    progress: dict = None
    stopping: bool = False
    paused: bool = False
    small: bool = False
    direct_cloud: bool = False
    size: int = 0

    def info(self):
        return dict(id=self.id, row=self.row, page=self.page, title=self.title, folder=self.folder,
                    group=self.group, position=self.position, size=self.size)


def load_history(path):
    items = read_json(path, [])
    if not isinstance(items, list):
        return []
    return [v for v in items if isinstance(v, dict) and isinstance(v.get("row"), dict)
            and all(isinstance(v["row"].get(k), str) for k in ("file", "page", "version", "kind"))
            and all(isinstance(v.get(k), str) for k in ("id", "folder", "page", "title"))
            and isinstance(v.get("result"), dict) and isinstance(v.get("finished"), int)
            and isinstance(v.get("progress"), dict) and isinstance(v.get("group"), str)
            and isinstance(v.get("position"), int)]


class Bridge(QObject):
    updateUI = Signal(str)
    presence_update = Signal(object)
    returned_job = Signal(object)
    returned = Signal(object)
    stopped = Signal()

    def __init__(self, parent, data, snapshot=False):
        super().__init__(parent)
        self.snapshot = snapshot
        self.store = Catalog(data / "catalog")
        self.pref_file = data / "preferences.json"
        self.prefs = load_preferences(self.pref_file)
        self.presence = Presence(data, self.presence_update.emit, snapshot=snapshot)
        self.presence_update.connect(self.show_presence)
        self.seed = read_json(WEB / "starter.json", {})
        self.seed.update(read_json(WEB / "vendors.json", {}))
        self.brand = "xiaomi"
        self.current_models = {}
        self.restore_favorites()
        self.source_pages = {}
        self.supplements = {}
        self.backups = {}
        self.pages = {}
        self.records = {}
        self.labels = {}
        self.jobs = {}
        self.running = set()
        self.shutdown = False
        self.updating_group = False
        self.bandwidth = None
        self.history_file = data / "downloads.json"
        self.history = load_history(self.history_file)
        self.pending = set()
        self.pool = threading.BoundedSemaphore(3)
        self.returned.connect(self._deliver)
        self.returned_job.connect(self.job_event)
        self.timer = QTimer(self)
        self.timer.setInterval(SYNC_MS)
        self.timer.timeout.connect(lambda: self.request_index(True))

    def restore_favorites(self):
        """兼容只有代号的旧收藏。只读本地目录，缺失的记录仍可取消收藏。"""
        saved = self.prefs["favorite_info"]
        missing = set(self.prefs["favorites"]) - saved.keys()
        for brand in ("xiaomi", *vendors.SOURCES):
            if not missing:
                break
            path = INDEX if brand == "xiaomi" else "@" + brand
            for record in (self.store.cached(path), self.seed.get(path, {})):
                if not isinstance(record.get("data"), list):
                    continue
                for d in record["data"]:
                    if not isinstance(d, dict) or not isinstance(d.get("name"), str):
                        continue
                    code = d.get("code")
                    if isinstance(code, str) and code in missing:
                        saved[code] = favorite_info(d, brand)
                        missing.remove(code)

    def post(self, kind, **kwargs):
        self.updateUI.emit(json.dumps(dict(type=kind, **kwargs), ensure_ascii=False))

    @Slot(object)
    def show_presence(self, event=None):
        if event is not None:
            self.presence.accept(event)
        self.post("presence", enabled=self.presence.enabled, status=self.presence.status,
                  available=not self.snapshot)

    def persist(self):
        try:
            save_json(self.pref_file, self.prefs)
        except OSError:
            self.post("notice", message="偏好设置仅在本次运行中生效")
        self.post("preferences", prefs=self.prefs)

    def request_index(self, fresh):
        path = "@"+self.brand if self.brand in vendors.SOURCES else INDEX
        self.request("index", path, "", fresh)

    def request(self, kind, path, filename, fresh):
        key = (kind, path, filename)
        if key in self.pending:
            return
        cache_key = path + ("|" if path.startswith("@") and filename else "") + filename
        cached = self.store.cached(cache_key) or self.seed.get(cache_key)
        sources = [path, *self.supplements.get(path, [])] if kind=="versions" else [path]
        if len(sources)>1:
            available = [self.store.cached(k) or self.seed.get(k) for k in sources]
            cached = feeds.unified_versions([r for r in available if r]) if any(available) else None
        if cached and (not fresh or kind == "index" or self.snapshot
                                          or (kind == "versions" and path not in self.records)):
            self.accept_record(kind, path, filename, cached, cached=True)
        if self.snapshot:
            if not cached:
                self.post("failure", action=kind, path=path, file=filename, message="离线预览没有此记录")
            return
        self.pending.add(key)

        def work():
            try:
                with self.pool:
                    if len(sources)==1:
                        record = self.store.get(path,filename,fresh)
                    else:
                        records = []
                        for source in sources:
                            try:
                                records.append(self.store.get(source,"",fresh))
                            except (OSError,ValueError):
                                fallback = self.store.cached(source) or self.seed.get(source)
                                records.append(dict(data=fallback["data"] if fallback else [],time=0,warning="有来源暂未同步"))
                        record = feeds.unified_versions(records)
                        if not record["data"]:
                            raise ValueError("未取得此地区的版本数据")
                self.returned.emit((key, record, None))
            except Exception as e:
                message = str(e) if isinstance(e, ValueError) else "目录同步失败，请稍后刷新"
                self.returned.emit((key, cached, message))
        daemon(work)

    @Slot(object)
    def _deliver(self, result):
        key, record, error = result
        self.pending.discard(key)
        kind, path, filename = key
        if not record:
            self.post("failure", action=kind, path=path, file=filename, message=error)
            return
        try:
            self.accept_record(kind, path, filename, record, cached=bool(error), error=error)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            self.post("failure", action=kind, path=path, file=filename, message=str(exc))

    def accept_record(self, kind, path, filename, record, cached=False, error=None):
        data = record["data"]
        meta = dict(stamp=record["time"], cached=cached, snapshot=self.snapshot, warning=error or record.get("warning"))
        if kind == "index":
            # 只替换当前来源的映射。其它品牌的已选条目在切换后仍可提交。
            source = vendors.vendor(path)
            pages = {r["page"]: m["code"] for m in data for r in m["regions"]}
            for old in self.source_pages.get(source, set()) - pages.keys():
                self.pages.pop(old, None)
                self.labels.pop(old, None)
                self.supplements.pop(old,None)
            self.source_pages[source] = set(pages)
            self.pages.update(pages)
            self.supplements.update({r["page"]:r.get("also",[]) for m in data for r in m["regions"]})
            self.labels.update({r["page"]: m["name"] + (" · " + r["name"] if source not in vendors.PLUS
                                                        and r["name"] != "按型号查看" else "")
                                for m in data for r in m["regions"]})
            if source == (self.brand if self.brand in vendors.SOURCES else "xiaomi"):
                self.current_models = {d["code"]: d for d in data}
                saved = self.prefs["favorite_info"]
                changed = False
                for code in self.prefs["favorites"]:
                    if code in self.current_models:
                        brand = saved.get(code, {}).get("brand", self.brand)
                        item = favorite_info(self.current_models[code], brand)
                        if item != saved.get(code):
                            saved[code] = item
                            changed = True
                if changed:
                    self.persist()
                self.post("index", devices=data, path=path, brand=self.brand,
                          source=vendors.SOURCES.get(source, "XiaomiROM"), **meta)
        elif kind == "versions":
            hints = {r["file"]:r.get("known") for r in self.seed.get(path,{}).get("data",[]) if r.get("known")}
            if hints:
                data = [dict(r,known=hints[r["file"]]) if r["file"] in hints else r for r in data]
            self.records[path] = {r["file"]: r for r in data}
            self.post("versions", path=path, rows=data, **meta)
        else:
            backup = data.get("backup")
            if backup and vendors.vendor(path) in vendors.PLUS and vendors.cloud_backup("]("+backup+")")==backup:
                self.backups[(path,filename)] = backup
            else:
                self.backups.pop((path,filename),None)
            meta["backup"] = (path,filename) in self.backups
            if data.get("external"):
                self.post("routes", file=filename, routes=[], external=True, note=data["note"], **meta)
                return
            lines = M.listed_mirrors(data["urls"], filename, vendors.vendor(path))
            self.post("routes", file=filename, routes=[dict(tag=m["tag"], host=m["host"]) for m in lines],
                      md5=data.get("md5"), sha256=data.get("sha256"), **meta)

    @property
    def busy(self):
        return bool(self.jobs)

    def save_history(self):
        try:
            save_json(self.history_file, self.history)
        except OSError:
            self.post("notice", message="下载记录仅在本次运行中可见")

    def check_cloud(self, items):
        # 只有用户点击下载后才探测公开网盘，不在浏览机型时预取固件。
        selected = {}
        for item in items:
            row = self.records.get(item.get("page"),{}).get(item.get("file"))
            if item.get("retry"):
                row = next((v["row"] for v in self.history if v["id"]==item["retry"]),None)
            if row and row.get("drive") and row["drive"]==item.get("drive"):
                selected[row["drive"]] = row["file"]

        def inspect():
            direct = []
            for fid, filename in selected.items():
                if self.shutdown:
                    return
                if self.snapshot:
                    continue
                url = feeds.drive_url(fid)
                try:
                    with self.pool:
                        if feeds.resolve_public(url,filename)==url:
                            direct.append(fid)
                except feeds.FAILURES:
                    # 不可达时保留确认，入队后在单个任务展示具体失败原因。
                    continue
            if not self.shutdown:
                self.post("cloudChecked", direct=direct)
        daemon(inspect)

    def enqueue(self, items, batch=False):
        if not isinstance(items, list) or not items or self.shutdown:
            raise ValueError("请先选择要下载的固件")
        allocated = {job.row["file"].casefold() for job in self.jobs.values()}
        accepted = []
        group = uuid.uuid4().hex
        for item in items:
            page, filename = item.get("page"), item.get("file")
            row = self.records.get(page, {}).get(filename) if page in self.pages else None
            title = self.labels.get(page)
            if item.get("retry"):
                old = next((x for x in self.history if x["id"] == item["retry"]), None)
                if old:
                    row, page, title = old["row"], old["page"], old["title"]
            if not row or row.get("external") or not title or row["file"].casefold() in allocated:
                continue
            if row.get("region") and not item.get("retry") and not title.endswith(" · " + row["region"]):
                title += " · " + row["region"]
            direct_cloud = bool(row.get("drive") and item.get("directCloud")==row["drive"])
            if row.get("drive") and not direct_cloud and item.get("archiveConfirmed")!=row["drive"]:
                continue
            allocated.add(row["file"].casefold())
            job = Download(uuid.uuid4().hex, row, page, title, self.prefs["folder"], group, len(accepted))
            job.direct_cloud = direct_cloud
            accepted.append(job.info())
            self.jobs[job.id] = job
        if not accepted:
            raise ValueError("所选文件已在下载或目录已变化，请重新选择")
        self.post("queued", jobs=accepted, batch=batch)
        if len(accepted) < len(items):
            self.post("notice", message="已跳过重复或当前目录中不存在的固件")
        self.schedule()

    def schedule(self):
        if self.shutdown or self.updating_group:
            return
        if self.bandwidth is None:
            self.bandwidth = TransferPool(self.prefs["limit"])
        # 常规批次保留两个空位给独立任务。小文件在 SSD 上可以借用空位。
        while len(self.running) < 5:
            used = [self.jobs[k].group for k in self.running]
            small = {g for g in used if all(self.jobs[k].small for k in self.running if self.jobs[k].group == g)}
            # 网盘有独立的共享配额。它只占一个文件槽，排队的存档不挡住后面的厂商直链。
            cloud_busy = any(self.jobs[k].row.get("drive") for k in self.running)
            waiting = [j for j in self.jobs.values() if j.id not in self.running and not j.paused
                       and not (cloud_busy and j.row.get("drive"))
                       and (used.count(j.group) < 3 or j.group in small)]
            if not waiting:
                break
            job = min(waiting, key=lambda j: used.count(j.group))
            self.running.add(job.id)
            self.post("stage", id=job.id, key="fetch")
            daemon(lambda j=job: self.lookup(j))

    def lookup(self, job):
        try:
            with self.pool:
                record = feeds.file_routes(job.row,self.store.get)
            if record["data"].get("external"):
                raise ValueError(record["data"]["note"] + "，请在固件库查看来源页")
            data = record["data"]
            for field in ("drive","sha256","exact"):
                if job.row.get(field) and data.get(field)!=job.row[field]:
                    raise ValueError("文件标识已更新，请回到固件库刷新后重新选择")
            if data.get("drive"):
                if data["drive"]!=job.row.get("drive"):
                    raise ValueError("公开镜像已变化，请重新确认")
                url = data["urls"][0]
                if url!=feeds.drive_url(data["drive"]):
                    raise ValueError("公开存档标识不一致")
                if not job.direct_cloud:
                    data = dict(data,urls=[feeds.resolve_public(url,job.row["file"])])
            self.returned_job.emit((job.id, "launch", data))
        except Exception as exc:
            error = str(exc) if isinstance(exc, ValueError) else "获取下载线路失败，请重试"
            self.returned_job.emit((job.id, "done", dict(error=error)))

    def launch(self, job, data):
        urls, md5 = data["urls"], data.get("md5")
        brand = vendors.vendor(job.row["page"])
        lines = M.listed_mirrors(urls, job.row["file"], brand)
        self.post("routes", id=job.id, file=job.row["file"], md5=md5, sha256=data.get("sha256"), forTask=True,
                  routes=[dict(tag=m["tag"], host=m["host"]) for m in lines])
        engine = M.MiromEngine(urls[0], outdir=job.folder, limit_mbps=self.prefs["limit"],
                               max_conns=32, single=True, system_proxy=True, protect_existing=True,
                               transfer_pool=self.bandwidth, transfer_group=job.group,
                               catalog_urls=urls, catalog_brand=brand, catalog_file=job.row["file"],
                               catalog_version=job.row["version"], catalog_sha256=data.get("sha256"),
                               catalog_size=data.get("exact"), extra_args={"md5": md5})
        job.engine = engine
        engine.on_stage = lambda key, label, *_: self.post("stage", id=job.id, key=key, label=label)
        engine.on_progress = lambda d: self.returned_job.emit((job.id, "progress", d))
        engine.on_measure = lambda d: self.post("speed", id=job.id, rows=d["probe"], winner=d["chosen"])
        engine.on_log = lambda line: self.post("log", id=job.id, line=line)
        engine.on_meta = lambda d: self.returned_job.emit((job.id, "meta", d))
        engine.on_done = lambda r: self.returned_job.emit((job.id, "done", r))
        engine.on_error = lambda s: self.returned_job.emit((job.id, "done", dict(error=s.splitlines()[0][:180])))
        engine.start()

    @Slot(object)
    def job_event(self, event):
        key, kind, data = event
        job = self.jobs.get(key)
        if not job:
            return
        if kind == "launch":
            try:
                self.launch(job, data)
            except (KeyError, TypeError, ValueError, RuntimeError, OSError, IndexError) as exc:
                self.finish(job, dict(error=str(exc)[:180] or "没有可用线路"))
        elif kind == "meta":
            job.size = size = data.get("size", 0)
            self.post("meta", id=key, size=size)
            # 24 MiB 的单文件最多需要 6 个连接，5 个小文件仍在 32 连接预算内。
            job.small = not self.prefs["limit"] and data.get("disk_type") == "ssd" and 0 < size <= 24 * M.MB
            if job.small:
                self.schedule()
        elif kind == "progress":
            job.progress = {k: data[k] for k in ("done", "total", "elapsed", "avg", "peak", "pct")}
            job.progress["windowSeconds"] = 3
            self.post("progress", id=key, progress=data)
        elif kind == "done":
            self.finish(job, data)

    def finish(self, job, result):
        self.jobs.pop(job.id)
        self.running.discard(job.id)
        short = {k: result[k] for k in ("ok", "cancelled", "error", "mode", "resumable", "verification",
                                        "full_md5", "full_sha256", "selected") if k in result}
        finished = int(time.time())
        self.history.insert(0, dict(**job.info(), result=short, progress=job.progress or {}, finished=finished))
        keep = set(list(dict.fromkeys(x["group"] for x in self.history))[:100])
        keep.update(j.group for j in self.jobs.values())
        self.history = [x for x in self.history if x["group"] in keep]
        self.save_history()
        self.post("done", id=job.id, result=short, finished=finished)
        if self.busy:
            self.schedule()
        else:
            self.bandwidth = None
            self.stopped.emit()

    def cancel(self, job):
        if job.stopping:
            return
        job.stopping = True
        self.post("stopping", id=job.id)
        if job.engine:
            job.engine.cancel()
        else:
            self.finish(job, dict(cancelled=True))

    def stop(self):
        self.shutdown = True
        for job in list(self.jobs.values()):
            self.cancel(job)

    def pause(self, job):
        if job.stopping:
            return
        if job.engine:
            engine = job.engine
            changed = engine.resume() if engine.is_paused() else engine.pause()
            if not changed:
                return
            job.paused = engine.is_paused()
        elif job.id not in self.running:
            job.paused = not job.paused
        else:
            return
        self.post("paused", id=job.id, paused=job.paused)
        self.schedule()

    def control_group(self, group, action):
        # 避免在遍历批次、取消排队项的过程中又启动了下一个文件。
        targets = [j for j in self.jobs.values() if j.group == group]
        self.updating_group = True
        try:
            for j in targets:
                if action == "cancelGroup":
                    self.cancel(j)
                elif j.paused != (action == "pauseGroup"):
                    self.pause(j)
        finally:
            self.updating_group = False
        if self.busy:
            self.schedule()

    @Slot(str)
    def send(self, raw):
        try:
            self.handle(json.loads(raw))
        except (ValueError, TypeError, KeyError, OSError, RuntimeError) as e:
            self.post("notice", message=str(e) if isinstance(e, ValueError) else "操作未完成，请重新选择")

    def handle(self, msg):
        action = msg["action"]
        page = msg.get("page", "")
        if action == "ready":
            self.post("init", prefs=self.prefs, version=M.VERSION, displayVersion=DISPLAY_VERSION,
                      history=self.history, countries=vendors.REGIONS, contactQQ=CONTACT_QQ,
                      guide=not self.snapshot and not self.prefs["brand_guide_seen"],
                      references={group: list(sites) for group, sites in REFERENCES.items()})
            self.presence.start()
            self.show_presence()
            self.request_index(True)
            if not self.snapshot:
                self.timer.start()
        elif action == "presence":
            try:
                self.presence.change(msg.get("enabled"))
            finally:
                self.show_presence()
        elif action == "brand" and msg.get("brand") in vendors.BRANDS:
            self.current_models = {}
            self.brand = msg["brand"]
            self.request_index(True)
        elif action == "reference":
            url = REFERENCES.get(msg.get("group"), {}).get(msg.get("site"))
            if not url or not QDesktopServices.openUrl(QUrl(url)):
                raise ValueError("无法打开引用站点")
        elif action == "copyQQ":
            QApplication.clipboard().setText(CONTACT_QQ)
            self.post("notice", message="已复制作者 QQ 号")
        elif action in ("source","backup"):
            record = self.records.get(page, {}).get(msg.get("file"))
            if not record or page not in self.pages or not page.startswith("@"):
                raise ValueError("请重新选择机型")
            if action=="backup":
                url = self.backups.get((record["page"],record["file"]))
                if not url:
                    raise ValueError("该版本没有登记的备用网盘")
            else:
                url = vendors.source_url(record["page"])
            if not QDesktopServices.openUrl(QUrl(url)):
                raise ValueError("无法打开来源网页")
        elif action == "sync":
            self.request_index(True)
        elif action == "versions" and page in self.pages:
            if vendors.vendor(page) != (self.brand if self.brand in vendors.SOURCES else "xiaomi"):
                return
            if self.prefs["last_by_brand"].get(self.brand) != page and not self.snapshot:
                self.prefs["last_by_brand"][self.brand] = page
                if self.brand == "xiaomi":
                    self.prefs["last"] = page
                self.persist()
            self.request("versions", page, "", bool(msg.get("fresh")))
        elif action == "routes":
            record = self.records.get(page, {}).get(msg.get("file"))
            if page not in self.pages or not record or record.get("external"):
                self.post("failure", action=action, path=page, file=msg.get("file"), message="版本列表已更新，请重新选择")
                return
            self.request(action, record["page"], record["file"], bool(msg.get("fresh")))
        elif action=="checkCloud":
            self.check_cloud(msg["items"])
        elif action in ("batch", "start"):
            self.enqueue(msg["items"] if action == "batch" else [msg], action == "batch")
        elif action == "clearHistory":
            live = {j.group for j in self.jobs.values()}
            self.history = [x for x in self.history if x["group"] in live]
            self.save_history()
            self.post("cleared")
        elif action == "guideSeen" and not self.prefs["brand_guide_seen"]:
            self.prefs["brand_guide_seen"] = True
            self.persist()
        elif action == "favorite" and isinstance(msg.get("code"), str):
            code = msg["code"]
            stars = self.prefs["favorites"]
            saved = self.prefs["favorite_info"]
            if code in stars:
                stars.remove(code)
                saved.pop(code, None)
            elif code in self.current_models:
                stars.append(code)
                saved[code] = favorite_info(self.current_models[code], self.brand)
            else:
                return
            self.persist()
        elif action in ("pauseGroup", "resumeGroup", "cancelGroup"):
            self.control_group(msg["group"], action)
        elif action in ("cancel", "pause"):
            job = self.jobs.get(msg.get("id"))
            if job:
                (self.cancel if action == "cancel" else self.pause)(job)
        elif action == "open":
            current = self.jobs.get(msg.get("id"))
            old = next((r for r in self.history if r["id"] == msg.get("id")), {})
            folder = current.folder if current else old.get("folder", self.prefs["folder"])
            if old and not os.path.isdir(folder):
                raise ValueError("原下载目录已移动或不存在")
            os.makedirs(folder, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(folder)):
                raise ValueError("无法打开下载目录")
        elif action in ("folder", "reset", "limit"):
            if self.busy:
                raise ValueError("请在任务结束后修改下载设置")
            if action == "limit":
                limit = float(msg["value"])
                if not 0 <= limit <= 10000:
                    raise ValueError("请输入有效的下载速度")
                self.prefs["limit"] = round(limit, 2)
            else:
                folder = downloads_dir() if action == "reset" else QFileDialog.getExistingDirectory(
                    self.parent(), "选择下载目录", self.prefs["folder"])
                if not folder:
                    return
                self.prefs["folder"] = folder
            self.persist()
            self.post("notice", message="已保存下载设置")
        else:
            raise ValueError("任务或目录已发生变化，请刷新")


class Window(QMainWindow):
    def __init__(self, data, snapshot=False):
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.setWindowIcon(QIcon(str(ROOT / "assets/logo.ico")))
        self.resize(1240, 810)
        self.setMinimumSize(900, 570)
        self.closing = False
        self.server = serve()
        self.view = QWebEngineView(self)
        self.setCentralWidget(self.view)
        self.view.setContextMenuPolicy(Qt.NoContextMenu)
        self.view.setAcceptDrops(False)
        self.guard = LocalOnly(self.server, self)
        page = self.view.page()
        page.setUrlRequestInterceptor(self.guard)
        self.channel = QWebChannel(self)
        self.bridge = Bridge(self, data, snapshot)
        self.bridge.stopped.connect(self.check_close)
        self.channel.registerObject("app", self.bridge)
        page.setWebChannel(self.channel)
        for name in ("JavascriptCanOpenWindows", "LocalContentCanAccessRemoteUrls",
                     "LocalContentCanAccessFileUrls", "PluginsEnabled", "FullScreenSupportEnabled",
                     "AllowRunningInsecureContent", "NavigateOnDrop"):
            attr = getattr(QWebEngineSettings.WebAttribute, name, None)
            if attr is not None:
                page.settings().setAttribute(attr, False)
        self.view.setUrl(QUrl("http://" + self.server.base + "/"))

    def check_close(self):
        if self.closing:
            QTimer.singleShot(0, self.close)

    def closeEvent(self, event):
        if self.bridge.busy:
            self.closing = True
            self.bridge.stop()
            event.ignore()
            return
        self.bridge.timer.stop()
        self.bridge.presence.close()
        self.server.shutdown()
        self.server.server_close()
        super().closeEvent(event)


def main():
    parser = argparse.ArgumentParser(description="白熊下载器 桌面版")
    parser.add_argument("--version", "-V", action="version", version="白熊下载器 " + M.VERSION)
    parser.add_argument("--selftest", "--check", action="store_true")
    parser.add_argument("--shot", metavar="PNG")
    parser.add_argument("--diag", metavar="FILE")
    parser.add_argument("--setup-presence", choices=("on", "off"), help="仅保存安装向导的在线状态同步选择")
    args = parser.parse_args()
    if args.setup_presence:
        app = QCoreApplication([sys.argv[0]])
        app.setApplicationName("MiRom")
        folder = QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)
        if not folder:
            return 1
        record_setup_choice(Path(folder), args.setup_presence == "on")
        return 0
    if args.selftest or args.diag:
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            print("白熊下载器", M.VERSION, sys.version)
            status = M.selftest()
        if sys.stdout:
            print(log.getvalue())
        if args.diag or not sys.stdout:
            Path(args.diag or os.path.join(tempfile.gettempdir(), "mirom_selftest.txt")).write_text(
                log.getvalue(), encoding="utf-8")
        return status
    if args.shot:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
    app = QApplication([sys.argv[0]])
    # 保留旧的本机配置目录，升级后继续读取设置、收藏和断点记录。
    app.setApplicationName("MiRom")
    app.setApplicationDisplayName(WINDOW_TITLE)
    with contextlib.ExitStack() as stack:
        data = (Path(stack.enter_context(tempfile.TemporaryDirectory())) if args.shot else
                Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)))
        w = Window(data, snapshot=bool(args.shot))
        if args.shot:
            w.resize(1280, 820)

            def capture():
                def ready(ok):
                    if not ok:
                        QTimer.singleShot(250, capture)
                        return
                    saved = w.view.grab().save(args.shot)
                    app.exit(0 if saved else 1)
                w.view.page().runJavaScript(
                    "document.body.dataset.ready==='yes' && document.fonts.size===3 && "
                    "Array.from(document.fonts).every(f=>f.status==='loaded') && "
                    "document.querySelectorAll('.brand img, .pay-window img').length===3 && "
                    "Array.from(document.querySelectorAll('.brand img, .pay-window img')).every(i=>i.naturalWidth>0)",
                    ready)
            QTimer.singleShot(1250, capture)
            QTimer.singleShot(30000, lambda: app.exit(2))
        w.show()
        code = app.exec()
        w.bridge.presence.finish()
        if args.shot:
            w.close()
        return code


if __name__ == "__main__":
    sys.exit(main())
