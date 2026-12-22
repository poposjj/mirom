"""厂商目录适配。界面只能选择服务端登记过的机型、版本及来源页。"""
from concurrent.futures import ThreadPoolExecutor
from html import unescape
import hashlib
import threading
import time
import re
import feeds
from urllib.parse import quote, unquote, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, HTTPSHandler

from bs4 import BeautifulSoup

PLUS = {"oneplus": "OnePlus_Roms", "oppo": "OPPO_Roms", "realme": "Realme_Roms"}
ARCHIVE = {"huawei": "huaweistockrom.com", "honor": "huaweistockrom.com",
           "vivo": "vivofirmware.com", "iqoo": "vivofirmware.com"}
MOBILE = {"vivo": ("in", "id", "my", "th"), "iqoo": ("in", "id")}
REGIONS = dict(id="印度尼西亚", my="马来西亚", th="泰国", dz="阿尔及利亚", tn="突尼斯",
    gh="加纳", ma="摩洛哥", eg="埃及", ke="肯尼亚", ng="尼日利亚", za="南非", tz="坦桑尼亚",
    af="阿富汗", ge="格鲁吉亚", bt="不丹", kg="吉尔吉斯斯坦", tj="塔吉克斯坦", pg="巴布亚新几内亚",
    az="阿塞拜疆", au="澳大利亚", bd="孟加拉国", kh="柬埔寨", kz="哈萨克斯坦", la="老挝", mm="缅甸",
    np="尼泊尔", pk="巴基斯坦", ph="菲律宾", sg="新加坡", lk="斯里兰卡", uz="乌兹别克斯坦", vn="越南",
    hk="中国香港", rs="塞尔维亚", at="奥地利", cz="捷克", de="德国", eu="欧洲", pl="波兰", es="西班牙",
    it="意大利", fr="法国", uk="英国", tr="土耳其", pt="葡萄牙", hu="匈牙利", nl="荷兰", sk="斯洛伐克",
    si="斯洛文尼亚", hr="克罗地亚", gr="希腊", bg="保加利亚", ro="罗马尼亚", by="白俄罗斯", ru="俄罗斯",
    ua="乌克兰", ni="尼加拉瓜", mx="墨西哥", pe="秘鲁", cl="智利", pa="巴拿马", co="哥伦比亚",
    ye="也门", kw="科威特", om="阿曼", bh="巴林", qa="卡塔尔", il="以色列", iq="伊拉克", jo="约旦",
    lb="黎巴嫩", sa="沙特阿拉伯", ae="阿联酋")
REGIONS.update({"in":"印度","cn":"中国","tw":"中国台湾","jp":"日本","kr":"韩国","us":"美国","gb":"英国"})
_locale_cache = {}
_locale_lock = threading.Lock()


def region_name(area):
    country = area.split("-")[0]
    return REGIONS.get(country,country.upper())


def locales(brand, load):
    areas = {a:a for a in MOBILE[brand]}
    try:
        text = load(f"https://www.{brand}.com/in/index/ipredirection")
    except feeds.FAILURES:
        return areas, False
    count = 0
    for link in BeautifulSoup(text,"html.parser").select("a.vep-country-link[data-code]"):
        value = link["data-code"].lower()
        code = value.split("/")[0]
        if code in ("cn","en","zz") or not re.fullmatch(r"[a-z]{2}(?:/[a-z]{2})?",value):
            continue
        count += 1
        if code not in areas or value==code or value.endswith("/en"):
            areas[code]=value.replace("/","-")
    return areas, bool(count)


def locale_models(brand, area, url, load):
    # 切换品牌时复用同一地区的机型表。版本详情始终单独更新。
    if load!=fetch_public:
        return mobile_index(brand,area,load(url)), True
    with _locale_lock:
        stamp, previous = _locale_cache.get(url, (0,[]))
    if previous and time.monotonic()-stamp<1800:
        return previous, True
    try:
        rows = mobile_index(brand,area,load(url))
    except feeds.FAILURES:
        rows = []
    if not rows:
        return previous, False
    with _locale_lock:
        _locale_cache[url] = (time.monotonic(),rows)
    return rows, True

YUN = "https://yun.daxiaamu.com/"
SITES = {"realmefirmware.com", "update.hihonorcdn.com", "vivoota.vercel.app", "gist.githubusercontent.com", "api.github.com", "raw.githubusercontent.com",
         "yun.daxiaamu.com", "www.vivo.com", "www.iqoo.com", *ARCHIVE.values()}
SOURCES = dict(oneplus="欧加真 · oplusrom", oppo="欧加真 · oplusrom", realme="欧加真 · oplusrom",
               vivo="vivo 官网 · OTA · 存档", iqoo="iQOO 官网 · OTA · 存档",
               huawei="华为 CDN · Stock ROM", honor="荣耀 CDN · Stock ROM")
BRANDS = {"xiaomi", "redmi", "poco", *SOURCES}
MAX_PAGE = 5 * 1024 * 1024


def vendor(key):
    return key.split("/", 1)[0][1:] if key.startswith("@") else "xiaomi"


def safe_page(url):
    p = urlsplit(url)
    return p.scheme == "https" and p.netloc in SITES and (not p.fragment or p.netloc=="vivoota.vercel.app")


class Redirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not safe_page(newurl) or urlsplit(req.full_url).netloc != urlsplit(newurl).netloc:
            raise ValueError("来源页跳转到未登记站点")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_public(url):
    if not safe_page(url):
        raise ValueError("无效的固件目录")
    req = Request(url, headers={"User-Agent": "MiRom/4.0 (+https://github.com/poposjj/WhiteBear-Downloader)",
                                "Accept-Encoding": "identity"})
    handlers = [Redirects()]
    if url.startswith(feeds.HONOR):
        handlers.append(HTTPSHandler(context=feeds.honor_context()))
    with build_opener(*handlers).open(req, timeout=10) as response:
        data = response.read(MAX_PAGE + 1)
        if len(data) > MAX_PAGE:
            raise ValueError("目录页面过大")
        return data.decode("utf8", "replace")


def slug(value):
    value = unquote(value.strip("/"))
    if not value or len(value) > 190 or value in (".", "..") or re.search(r"[/\\?#%\x00-\x1f]", value):
        raise ValueError("目录名称无效")
    return value


def source_url(key):
    """从受限的目录键生成来源地址。外部传入任意 URL 不会被采用。"""
    b, *segments = key[1:].split("/")
    if not key.startswith("@"):
        raise ValueError("目录不存在")
    extra = feeds.extra_url(key)
    if extra:
        return extra
    if b in PLUS and len(segments) in (1, 2):
        return YUN + PLUS[b] + "/" + "".join(quote(slug(x), safe="") + "/" for x in segments)
    if len(segments) == 2:
        area, code = segments
        if b in MOBILE and re.fullmatch(r"(?!zz)[a-z]{2}(?:-[a-z]{2})?",area) and re.fullmatch(r"\d{1,8}", code):
            return f"https://www.{b}.com/{area.replace('-', '/')}/support/upgradePackageData?id={code}"
        if b in ARCHIVE and area == "archive" and re.fullmatch(r"(?:vivo-)?"+b+r"-[a-z0-9-]{1,150}", code):
            return f"https://{ARCHIVE[b]}/{code}/"
    raise ValueError("找不到该机型的来源页")


def direct(url, brand):
    """限定为厂商 HTTPS 固件和经单独确认的公开网盘文件。"""
    try:
        p = urlsplit(url)
        host = p.hostname or ""
        if (p.scheme != "https" or host != p.netloc or p.fragment or not url.isascii()
                or re.search(r"[\s\\\x00-\x1f]", url) or ".." in unquote(p.path)):
            return False
        if brand in ARCHIVE and feeds.is_drive(url):
            return True
        if brand=="honor":
            return url.startswith(feeds.HONOR) and bool(re.fullmatch(
                r"v\d+/f1/full/update_full_(?:base|preload|cust)[\w.-]*\.zip",url[len(feeds.HONOR):]))
        if brand=="huawei":
            return url.startswith(feeds.HUA_CDN) and bool(re.fullmatch(r"[a-z0-9]+/v3/[a-zA-Z0-9_-]+/full/update[\w.-]*\.zip",url[len(feeds.HUA_CDN):]))
        if brand in PLUS:
            return bool(host.endswith((".allawnfs.com", ".allawnofs.com", ".coloros.com", ".allawnos.com",
                                       ".allawntech.com", ".heytapmobile.com", ".realme.com",
                                       ".oppo.com", ".oneplus.com", ".realme.net"))
                        and re.search(r"/[\w.+~-]+\.zip$", p.path, re.I))
        if brand in MOBILE:
            return bool(host.endswith((".vivoglobal.com", ".vivo.com", ".vivo.com.cn"))
                        and (re.search(r"/PD[\w.+~-]+\.zip$", p.path, re.I) or
                             re.fullmatch(r"/upgrade/(?:oem/files|upload/UpdateFiles)/[\w.+~-]{10,167}\.zip",p.path,re.I)))
    except (TypeError, ValueError):
        pass
    return False


def uid(key):
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def mirrors(urls, filename, brand):
    if not urls or len(urls) > 32 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+~-]{1,180}\.zip", filename):
        raise ValueError("未发现可直接下载的厂商固件")
    if brand in PLUS and not filename.startswith(brand+"-"):
        raise ValueError("厂商与文件名不符")
    result = []
    for url in dict.fromkeys(urls):
        if not direct(url, brand):
            raise ValueError("仅支持厂商公开的 HTTPS 固件直链")
        parsed = urlsplit(url)
        package = parsed.path.split("/")[-1]
        drive = feeds.is_drive(url)
        if drive and len(urls)!=1:
            raise ValueError("网盘文件不与其他线路混用")
        if not drive and package != (filename if brand in MOBILE else urlsplit(urls[0]).path.split("/")[-1]):
            raise ValueError("不同线路指向了不同固件")
        tag = "archive" if drive else "official" if len(urls) == 1 else "cdn-"+str(len(result)+1)
        result.append(dict(tag=tag, host=parsed.hostname, brand=brand, quality="?", referer=None,
                           path=parsed.path + ("?"+parsed.query if parsed.query else ""), note="公开网盘" if drive else "厂商直链"))
    return result


def plus_index(brand, html):
    devices = []
    for a in BeautifulSoup(html, "html.parser").select("a[href]"):
        href = a["href"]
        if brand == "oneplus":
            if not href.startswith("/OnePlus_Roms/"):
                continue
            href = href.removeprefix("/OnePlus_Roms/")
        elif not href.lower().startswith(("oppo ", "真我", "realme ")):
            continue
        try:
            name = slug(href)
        except ValueError:
            continue
        label = re.sub(r"^一加(?:OnePlus)?\s*", "一加 ", name, flags=re.I)
        if "备份" in label or "_backup" in label or not re.search(r"\d|Pad|Open|Watch|Find|Ace|Reno|Nord|GT", label, re.I):
            continue
        key = f"@{brand}/{name}"
        devices.append(dict(name=label, code=brand+":"+uid(key), display={"oppo":"OPPO", "oneplus":"OnePlus", "realme":"realme"}[brand],
                            regions=[dict(name="全部地区", page=key)]))
    return list({d['code']: d for d in devices}.values())


def plus_rows(page, html):
    rows = {}
    for a in BeautifulSoup(html, "html.parser").select("a[href]"):
        href = a["href"]
        if not href.endswith("/") or href.startswith(("/", "http")):
            continue
        try:
            title = slug(href)
        except ValueError:
            continue
        if re.search(r"ROOT|repack|代用|救砖|9008|OFP|备份|工具|内核|解锁|测试专用", title, re.I):
            continue
        match = re.search(r"(ColorOS|OxygenOS|RealmeUI|HydrogenOS|氧OS|氢OS|OOS|H2OS)\s*[-_ ]*(.+)", title, re.I)
        if not match or not re.search(r"\d", match[2]):
            continue
        area = re.search(r"\b(CN\d*|EX\d*|IN\d*|EU\d*|GLO|EEA|NA)\b", title, re.I)
        region = "国行" if area and area[1].upper().startswith("CN") else "海外" if area else "未标地区"
        suffix = re.search(r"_(IN|EU|GLO|EEA|NA)\b",title)
        if suffix:
            region = feeds.AREA[suffix[1]]
        elif area:
            region = feeds.AREA.get(area[1].upper().rstrip("0123456789"),region)
        key = page + "/" + title
        date = re.search(r"20\d\d-\d\d-\d\d", a.get_text())
        version = match[2].strip()
        desc = ("降级包 · " if "降级" in title else "") + match[1] + " · " + region
        stem = re.sub(r"[^A-Za-z0-9_.+]+", "-", version)[:66].strip("-")
        filename = f"{vendor(page)}-{stem}-{uid(key)}.zip"
        rows[key] = dict(page=key, file=filename, version=version, kind="recovery", android="",
                         channel=desc, size="待探测", date=date[0] if date else "—", region=region,
                         brand=vendor(page))
    return sorted(rows.values(), key=lambda r: (r["date"] != "—", r["date"], r["version"]), reverse=True)


def cloud_backup(html):
    # 每个版本最多保留一份网盘入口，仅供用户打开，不交给 HTTP 分段引擎。
    hit = re.search(r"\]\((https://pan\.quark\.cn/s/[A-Za-z0-9_-]{6,64})\)", html)
    return hit[1] if hit else None


def plus_links(page, html):
    # 只读取对应版本目录里的公开下载链接，不使用网盘或广告链接。
    links = [unescape(u) for u in re.findall(r'\[官方链接\]\((https://[^\s)]+)\)', html)]
    urls = list(dict.fromkeys(u for u in links if direct(u, vendor(page))))
    files = {urlsplit(u).path.split("/")[-1] for u in urls}
    if len(files) != 1:
        reason = ("此版本列出多个不同文件，请前往来源页核对" if files else
                  "厂商要求在线核验，未提供公开直链" if any("downloadCheck" in u for u in links)
                  else "仅有网盘或暂无可用的厂商直链")
        return dict(urls=[], external=True, note=reason, backup=cloud_backup(html))
    return dict(urls=urls[:32], original=files.pop(), md5=None, backup=cloud_backup(html))


def mobile_index(brand, area, html):
    models = []
    for li in BeautifulSoup(html, "html.parser").select("li.select-model-item[data-id]:not(.series-all)"):
        name, code = li.get_text(strip=True), li["data-id"]
        if not name or not code.isdigit() or not li.get("data-view-stat"):
            continue
        if brand == "vivo" and not name.lower().startswith(("vivo", "iqoo")):
            name = "vivo " + name
        model = re.sub(r"\s+", "", name).lower()
        models.append(dict(name=name, code=brand+":"+model, display="官方支持",
                           regions=[dict(page=f"@{brand}/{area}/{code}", name=region_name(area))]))
    return models


def mobile_rows(page, html):
    doc = BeautifulSoup(html, "html.parser")
    rows = []
    for a in doc.select("a.download[href],a#funtouchDownload[href]"):
        link = a['href']
        if not direct(link, vendor(page)):
            continue
        file = urlsplit(link).path.split("/")[-1]
        block = a.find_parent(class_="msg") or a.parent
        version = block.select_one("h2 i")
        version = version.get_text(strip=True) if version else file.split('-update')[0]
        vals = [el.get_text(strip=True) for el in block.select("p span")]
        size = re.sub(r"(\d)([MG])$", r"\1 \2B", vals[1]) if len(vals) > 1 else "待探测"
        rows.append(dict(page=page, file=file, version=version, android="", kind="recovery",
                         channel="厂商升级包", size=size, date=vals[0] if vals else "—",
                         brand=vendor(page), link=link, link_id=uid(link)))
    return rows


def archive_index(brand, xml):
    host = ARCHIVE[brand]
    devices = []
    for code in re.findall(r"<loc>https://"+re.escape(host)+r"/([a-z0-9-]{2,150})/?</loc>", xml):
        plain = code.removeprefix("vivo-") if "iqoo-" in code else code
        if not plain.startswith(brand+"-") or (brand == "vivo" and "iqoo-" in code):
            continue
        title = plain[len(brand)+1:].upper().replace("-", " ")
        title = re.sub(r"([A-Z0-9]+) (LX\d\w*|AL\d+|L\d+|W\d+\w*|NX\d+\w*|AN\d+)$", r"\1-\2", title)
        title = re.sub(r"\b(PRO|PLUS|NOVA|PAD|MATE|ULTRA|PURA|LITE|NEO|MAGIC|FOLD|PLAY)\b", lambda m:m[0].title(), title)
        name = dict(huawei="华为", honor="荣耀", vivo="vivo", iqoo="iQOO")[brand] + " " + title
        devices.append(dict(code=brand+":"+code, display="第三方存档", name=name,
                            regions=[dict(page=f"@{brand}/archive/{code}",name="按型号查看")]))
    return devices


def archive_rows(page, html):
    """每个 File Name 块只关联本块内的公开镜像，收费链接不会错配到上一条。"""
    doc = BeautifulSoup(html,"html.parser")
    for a in doc.select("a[href]"):
        drive = feeds.public_id(a["href"])
        if drive:
            a.insert_after(" DRIVE_FILE("+drive+") ")
    text = " ".join(doc.stripped_strings)
    rows = []
    for block in re.split(r"File Name\s*:\s*",text,flags=re.I)[1:]:
        found = re.match(r"([^<>]{1,210}?\.(?:zip|rar|7z))\s+File Size\s*:\s*([\d.,]+\s*[GMK]B)",block,re.I)
        if not found:
            continue
        f,size = found.groups()
        match = re.search(r"\d+(?:\.\d+){2,}(?:\.[A-Z]\w+)?",f)
        area = re.search(r"_(C\d{2,4})(?:[ER_]|\b)",f)
        drive = re.search(r"DRIVE_FILE\(([\w-]{18,100})\)",block)
        public = bool(drive and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+~-]{1,180}\.zip", f))
        region = area[1] if area else "未标地区"
        note = "第三方公开存档，下载前请核对型号" if public else "该文件需要授权或没有公开的 ZIP 镜像"
        row = dict(file=f, page=page, version=match[0] if match else f, size=size, date="—",
                   channel="第三方存档 · "+region, kind="archive", android="", origin=ARCHIVE[vendor(page)],
                   external=not public, brand=vendor(page), note=note,region=region)
        if public:
            row.update(drive=drive[1],known=1)
        rows.append(row)
    return rows


def _primary_index(brand, load):
    if brand in PLUS:
        return plus_index(brand, load(YUN+PLUS[brand]+"/")), ""
    host = ARCHIVE[brand]
    areas, listed = locales(brand,load) if brand in MOBILE else ({},True)
    urls = {a:f"https://www.{brand}.com/{a.replace('-', '/')}/support/system-update" for a in areas.values()}
    try:
        site = load(f"https://{host}/sitemap_index.xml")
        maps = re.findall(r"<loc>(https://"+re.escape(host)+r"/post-sitemap\d*\.xml)</loc>", site)
    except feeds.FAILURES:
        maps = []
    maps = maps or [f"https://{host}/post-sitemap.xml"] + ([f"https://{host}/post-sitemap2.xml"] if brand in ("honor","huawei") else [])
    urls.update({f"archive{i}":url for i,url in enumerate(dict.fromkeys(maps)) if i<40})
    def part(pair):
        key, url = pair
        try:
            if key.startswith("archive"):
                return archive_index(brand,load(url)), True
            return locale_models(brand,key,url,load)
        except feeds.FAILURES:
            return [], False
    found, missed = {}, [] if listed else ["官网地区列表"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for key,(results,ok) in zip(urls,pool.map(part,urls.items())):
            if not ok:
                missed.append("第三方存档" if key.startswith("archive") else region_name(key))
            for row in results:
                before = found.get(row["code"])
                if before:
                    before["regions"].extend(r for r in row["regions"] if r not in before["regions"])
                else:
                    found[row["code"]] = dict(row,regions=list(row["regions"]))
    return list(found.values()), ("部分来源未同步 · "+"、".join(dict.fromkeys(missed)) if missed else "")


def index_sources(brand, load=fetch_public):
    failures = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        second = pool.submit(feeds.extra_index,brand,load)
        try:
            base,warning = _primary_index(brand,load)
            if warning:
                failures.append(warning)
        except feeds.FAILURES:
            base = []
            failures.append("主目录暂不可用")
        try:
            others = second.result()
        except feeds.FAILURES:
            others = []
            failures.append("补充目录暂不可用")
    result = feeds.combine(brand,base,others)
    if brand=="realme":
        try:
            for page,model in feeds.stock_models(load,True).items():
                result.append(dict(name=model["name"],code=page,display="Realme Firmware",
                                   regions=[dict(page=page,name="多地区")]))
        except feeds.FAILURES:
            failures.append("真我历史目录暂不可用")
    return result, " · ".join(failures)


def load_vendor(path, filename="", load=fetch_public):
    b = vendor(path)
    if b not in SOURCES:
        raise ValueError("不支持的品牌")
    if path == "@"+b and not filename:
        devices, warning = index_sources(b, load)
        if not devices:
            raise ValueError("未能读取品牌目录")
        return devices, {"warning":warning}
    url = source_url(path)
    if feeds.extra_url(path):
        return feeds.extra_data(path,filename,load)
    html = load(url)
    if b in PLUS:
        if filename:
            if not filename.endswith("-"+uid(path)+".zip") or len(path.split("/")) != 3:
                raise ValueError("版本与所选固件不符")
            return plus_links(path, html), {}
        rows = plus_rows(path, html)
        try:
            label = path.split("/")[1].replace("一加OnePlus","一加")
            extra = feeds.plus_catalog(b,load).get(feeds.slim(label))
            if extra:
                rows.extend(sorted(extra[2],key=lambda r:r["version"],reverse=True))
        except feeds.FAILURES:
            pass
    elif "/archive/" in path:
        rows = archive_rows(path, html)
        if filename:
            chosen = next((r for r in rows if r.get("drive") and r["file"]==filename),None)
            if not chosen:
                raise ValueError("此文件暂无对应的公开镜像，请刷新目录")
            return dict(urls=[feeds.drive_url(chosen["drive"])], drive=chosen["drive"]), {}
    else:
        rows = mobile_rows(path, html)
        if filename:
            links = [r['link'] for r in rows if r["file"] == filename]
            if not links:
                raise ValueError("官网已更换版本，请刷新后重新选择")
            return dict(urls=links, md5=None), {}
        for row in rows:
            row.pop('link')
    if not rows:
        note = "官网未提供可直接下载的完整包" if b in MOBILE and "/archive/" not in path else "请在来源页核对可用固件"
        rows = [dict(page=path, file=uid(path), version="查看来源页", android="", kind="archive",
                     channel=note, size="—", date="—", external=True, brand=b, note=note)]
    return rows, {}
