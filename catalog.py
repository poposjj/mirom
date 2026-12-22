"""XiaomiROM 的公开目录、机型历史与下载详情。只保存结构化数据。"""
from collections import OrderedDict
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import ssl
import tempfile
from threading import Lock
import time
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

from bs4 import BeautifulSoup

import mirom
import vendors
import feeds

SITE = "https://xiaomirom.com"
INDEX = "/series/"
MAX_HTML = 12 * 1024 * 1024


class SourceUnavailable(ValueError):
    """目录暂时不可达，与明确的下架、拒绝访问或内容不符分开处理。"""


def page_path(value, section):
    ref = urlsplit(urljoin(SITE + "/", value))
    if (ref.scheme == "https" and ref.netloc == "xiaomirom.com" and not ref.query
            and re.fullmatch(r"/" + section + r"/[\w.+-]+/?", ref.path)
            and ".." not in ref.path):
        return ref.path
    return ""


def text(node):
    return node.get_text(" ", strip=True) if node else ""


def parse_index(html):
    items = OrderedDict()
    doc = BeautifulSoup(html, "html.parser")
    for title in doc.find_all("dt"):
        a = title.find("a", href=True)
        path = page_path(a["href"], "series") if a else ""
        links = title.find_next_sibling(["dt", "dd"])
        if not path or not links or links.name != "dd":
            continue
        code = path.strip("/").split("/")[-1]
        name = re.sub(r"\s*\(" + re.escape(code) + r"\)\s*$", "", text(a), flags=re.I)
        regions = {}
        for anchor in links.find_all("a", href=True):
            page = page_path(anchor["href"], "rom")
            if page and text(anchor):
                regions[page] = text(anchor)
        if regions and name:
            entry = items.setdefault(code, dict(code=code, name=name, regions={}))
            entry["regions"].update(regions)
    for entry in items.values():
        entry["regions"] = sorted(
            (dict(page=k, name=v) for k, v in entry["regions"].items()),
            key=lambda item: not item["name"].startswith("国行"))
    if not items:
        raise ValueError("机型目录为空，请稍后重试")
    return list(items.values())


def parse_versions(html):
    """每个下载入口和它之前的版本表、文件名绑定，区分同版本的不同包。"""
    doc = BeautifulSoup(html, "html.parser")
    records = {}
    for a in doc.find_all("a", href=True):
        path = page_path(a["href"], "download")
        if not path:
            continue
        block = a.find_parent("p") or a.parent
        match = re.search(r"([a-zA-Z0-9_+.-]+\.(?:zip|tgz|tar\.gz))\b", text(block), re.I)
        row = a.find_previous("tr")
        if not row or not match:
            continue
        cells = [text(td) for td in row.find_all("td")]
        if len(cells) < 7:
            continue
        name = match[1]
        version = cells[3]
        if not version or version.lower() not in name.lower():
            continue
        kind = "fastboot" if name.lower().endswith((".tgz", ".tar.gz")) else "recovery"
        channel = "稳定版" if "-stable-" in path else "开发版" if "-weekly-" in path or "-developer-" in path else "其他"
        if "incremental" in name.lower():
            kind = "ota"
        records[name] = dict(file=name, page=path, version=version, android=cells[4],
                             kind=kind, channel=channel, size=cells[5], date=cells[6])
    if not records:
        raise ValueError("当前地区未解析到版本，请刷新或切换地区")
    return sorted(records.values(), key=lambda r: (r["date"], r["kind"] == "recovery"), reverse=True)


def parse_routes(html, filename):
    """只读页面属性，不执行站点脚本。一个详情页可能同时列出线刷和卡刷。"""
    doc = BeautifulSoup(html, "html.parser")
    urls = {}
    digest = None
    for node in doc.find_all(["button", "a"]):
        links = re.findall(r"""window\.open\s*\(\s*['"]([^'"]+)['"]""", node.get("onclick", ""))
        links.append(node.get("href", ""))
        for link in links:
            if not link:
                continue
            url = urljoin(SITE, link).split("#", 1)[0]
            if not mirom.allowed_route(url, filename):
                continue
            host = urlsplit(url).hostname
            urls.setdefault(url, host)
            dl = node.find_parent("dl")
            if dl:
                fields = {text(dt).upper(): text(dt.find_next_sibling("dd")) for dt in dl.find_all("dt")}
                if fields.get("文件名", filename) == filename:
                    check = fields.get("MD5", "")
                    if re.fullmatch("[a-fA-F0-9]{32}", check):
                        digest = check.lower()
    if not urls:
        raise ValueError("此包没有匹配的公开下载线路，请刷新版本列表")
    return dict(urls=list(urls), md5=digest)


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as tmp:
        json.dump(data, tmp, ensure_ascii=False, separators=(",", ":"))
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def read_json(path, fallback=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback


class SiteRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        ref = urlsplit(newurl)
        if ref.scheme != "https" or ref.netloc != "xiaomirom.com":
            raise ValueError("索引站的重定向地址不受支持")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(path, old):
    headers = {"User-Agent": "mirom/" + mirom.VERSION + " (+https://github.com/poposjj/WhiteBear-Downloader)",
               "Accept": "text/html", "Accept-Encoding": "identity"}
    if old.get("etag"):
        headers["If-None-Match"] = old["etag"]
    if old.get("modified"):
        headers["If-Modified-Since"] = old["modified"]
    req = Request(SITE + path, headers=headers)
    try:
        with build_opener(SiteRedirects()).open(req, timeout=12) as response:
            raw = response.read(MAX_HTML + 1)
            if len(raw) > MAX_HTML:
                raise ValueError("索引页超出大小限制")
            return raw.decode("utf-8"), {"etag": response.headers.get("ETag"),
                                         "modified": response.headers.get("Last-Modified")}
    except HTTPError as exc:
        exc.close()
        if exc.code == 304 and old.get("data"):
            return None, {}
        raise


class Catalog:
    def __init__(self, root, loader=fetch):
        self.root = Path(root)
        self.loader = loader
        self.locks = [Lock() for _ in range(16)]

    def file(self, key):
        return self.root / (hashlib.sha256(key.encode()).hexdigest() + ".json")

    def cached(self, key):
        record = read_json(self.file(key))
        if isinstance(record, dict) and record.get("data") and isinstance(record.get("time"), int):
            return record
        return {}

    def download_routes(self, row, seed):
        """优先实时目录。目录不可达时只复用同一条目且带完整校验值的厂商地址。"""
        try:
            return feeds.file_routes(row, self.get)
        except SourceUnavailable:
            if row.get("drive") or row.get("external"):
                raise
            path, filename = row["page"], row["file"]
            brand = vendors.vendor(path)
            key = path + ("|" if path.startswith("@") else "") + filename
            for record in (self.cached(key), seed.get(key)):
                data = record.get("data") if isinstance(record, dict) else None
                if not isinstance(data, dict) or data.get("drive") or data.get("external"):
                    continue
                urls = data.get("urls")
                if not isinstance(urls, list) or not urls or not all(isinstance(u, str) for u in urls):
                    continue
                if brand == "xiaomi":
                    digest = data.get("md5")
                    prefix = mirom.embedded_hash(filename)
                    if (not isinstance(digest, str) or not re.fullmatch("[a-fA-F0-9]{32}", digest)
                            or not prefix or not digest.lower().startswith(prefix.lower())):
                        continue
                else:
                    digest = row.get("sha256")
                    if (not isinstance(digest, str) or not re.fullmatch("[a-fA-F0-9]{64}", digest)
                            or data.get("sha256") != digest or type(row.get("exact")) is not int
                            or row["exact"] <= 0 or data.get("exact") != row["exact"]
                            or row.get("link_id") and not all(vendors.uid(u) == row["link_id"] for u in urls)):
                        continue
                if any(feeds.is_drive(u) for u in urls):
                    continue
                mirom.listed_mirrors(urls, filename, brand)
                verified = (dict(md5=digest) if brand == "xiaomi"
                            else dict(sha256=digest, exact=row["exact"]))
                return dict(record, data=dict(urls=urls, local_route=True, **verified))
            raise

    def get(self, path, filename="", fresh=False):
        external = path.startswith("@")
        if external:
            if vendors.vendor(path) not in vendors.SOURCES:
                raise ValueError("品牌未登记")
        elif path == INDEX and not filename:
            parse = parse_index
        elif not filename and page_path(path, "rom") == path and path:
            parse = parse_versions
        elif filename and page_path(path, "download") == path and path:
            def parse(s):
                return parse_routes(s, filename)
        else:
            raise ValueError("目录记录无效")
        key = path + ("|" if external and filename else "") + filename
        with self.locks[hash(key) % len(self.locks)]:
            old = self.cached(key)
            if old and not fresh and 0 <= time.time() - old["time"] < 900:
                return old
            try:
                if external:
                    data, meta = vendors.load_vendor(path, filename)
                    if path == "@"+vendors.vendor(path) and old and len(data) < len(old["data"]) * 0.7:
                        raise ValueError("目录不完整，保留上次同步结果")
                    new = dict(data=data, **meta)
                else:
                    html, meta = self.loader(path, old)
                if not external and html is None:
                    new = dict(old)
                elif not external:
                    data = parse(html)
                    if path == INDEX and old and len(data) < len(old["data"]) * 0.7:
                        raise ValueError("目录疑似不完整，暂时保留上次结果")
                    new = dict(data=data, **meta)
                new["time"] = int(time.time())
            except (OSError, ValueError, EOFError, HTTPException) as exc:
                error = "目录请求失败，请检查网络" if not isinstance(exc, ValueError) else str(exc)
                if isinstance(exc, HTTPError):
                    error = f"站点返回 HTTP {exc.code}，请稍后刷新"
                if old and not (fresh and filename):
                    return dict(old, warning=error)
                if (isinstance(exc, (OSError, HTTPException))
                        and not isinstance(getattr(exc, "reason", exc), ssl.SSLError)
                        and (not isinstance(exc, HTTPError) or exc.code in (502, 503, 504))):
                    raise SourceUnavailable(error) from exc
                raise ValueError(error) from exc
            try:
                save_json(self.file(key), new)
            except OSError:
                return dict(new, warning="无法写入本地缓存")
            return new
