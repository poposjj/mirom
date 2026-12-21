"""公开固件目录。只读取数据，下载前将目录项重新匹配到同一文件。"""
import json
import ssl
import sys
import functools
from xml.etree import ElementTree as ET
import re
import threading
import time
from urllib.parse import quote, urlsplit, urlencode, parse_qs
from urllib.request import Request, build_opener, HTTPRedirectHandler
from http.client import HTTPException
from bs4 import BeautifulSoup

import vendors as V

STOCK = "https://realmefirmware.com/realme-firmware-update/"
VIVO = "https://vivoota.vercel.app/"
HUAWEI = "https://gist.githubusercontent.com/comicchang/079251aa0b0724d8f9da74fc66a01acf/raw"
HUA_CDN = "https://update.dbankcdn.com/download/data/pub_13/HWHOTA_hota_900_9/"
TREE = "https://api.github.com/repos/chlink2025/oplusrom/git/trees/main?recursive=1"
RAW = "https://raw.githubusercontent.com/chlink2025/oplusrom/main/links/"
HONOR = "https://update.hihonorcdn.com/TDS/data/bl/files/"
# 只索引公开记录的版本目录。机型、地区和版本来自包内 SOFTWARE_VER，
# 文件名、大小和完整压缩包摘要每次从厂商的 filelist.xml 解析。
MAGIC = {
    "MAP-AN10": ("荣耀 100 Pro MAP-AN10", "国行", (
        ("857238", "10.0.0.170", "base"), ("857239", "10.0.0.170(C00)", "cust"))),
    "MAG-AN00": ("荣耀 90 GT MAG-AN00", "国行", (("877297", "10.0.0.175", "base"),)),
    "ALI-LGRPG1-CHN": ("荣耀 X50 ALI-LGRPG1-CHN", "国行", (("878340", "9.0.0.230", "base"),)),
    "DNY-LGRP2-OVS": ("荣耀 400 DNY-LGRP2-OVS", "海外", (("955638", "11.0.0.1", "base"),)),
    "DNY-N39": ("荣耀 400 DNY-N39", "海外", (
        ("937669", "11.0.0.1(C900)", "cust"), ("937681", "10.0.0(C999)", "preload"))),
}
DRIVE = "https://drive.usercontent.google.com/download"
AREA = {"china":"国行", "india":"印度", "global":"国际版", "CN":"国行", "IN":"印度",
        "GLO":"国际版", "EU":"欧洲", "EEA":"欧洲", "NA":"北美", "ID":"印度尼西亚",
        "MY":"马来西亚", "TH":"泰国", "TW":"中国台湾", "RU":"俄罗斯", "PH":"菲律宾",
        "PK":"巴基斯坦", "VN":"越南", "BD":"孟加拉国", "TR":"土耳其", "JP":"日本"}
_cache = {}
_locks = {url:threading.Lock() for url in (VIVO+"catalog.json", HUAWEI, TREE, STOCK)}
FAILURES = (OSError, ValueError, EOFError, HTTPException, TypeError, KeyError)


def shared(url, load, refresh=False):
    # 三个品牌共用同一份目录。在一次同步中复用，内容文件仍按版本点取。
    if load != V.fetch_public:
        return load(url)
    with _locks[url]:
        now = time.monotonic()
        stamp, text = _cache.get(url, (0, ""))
        if not text or now-stamp >= (5 if refresh else 300):
            text = load(url)
            if not text or (url not in (HUAWEI,STOCK) and not text.lstrip().startswith("{")):
                raise ValueError("固件目录未返回有效数据")
            _cache[url] = (now, text)
        return text


@functools.lru_cache(maxsize=1)
def honor_context():
    if sys.platform == "win32":
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    return ssl.create_default_context()


def manifest(number):
    return HONOR + "v" + number + "/f1/full/filelist.xml"


def magic_rows(key, load):
    code = key.rsplit("/",1)[1]
    labels = {"base":"系统基础组件", "cust":"地区组件", "preload":"预装组件"}
    rows = []
    for number, version, part in MAGIC[code][2]:
        url = manifest(number)
        try:
            doc = load(url)
            if len(doc)>256000 or "<!" in doc:
                continue
            root = ET.fromstring(doc)
        except (ET.ParseError,*FAILURES):
            continue
        if root.findtext("packageType")!="full" or root.findtext("packageSolution")!=part:
            continue
        for item in root.findall("./files/file"):
            name = item.findtext("spath","")
            digest = item.findtext("sha256","").lower()
            size = item.findtext("size","")
            direct = url.rsplit("/",1)[0]+"/"+name
            if (not V.direct(direct,"honor") or not re.fullmatch("update_full_"+part+r"[\w.-]*\.zip",name)
                    or item.findtext("dpath")!=name or not re.fullmatch("[a-f0-9]{64}",digest)
                    or not re.fullmatch("[1-9][0-9]{1,11}",size)):
                continue
            rows.append(dict(page=key, file=f"{code}_v{number}_{name}", brand="honor", version=version,
                             kind="component", android="", channel="MagicOS · "+labels[part]+" · 非独立整包",
                             size=size_label(size), date="—", origin="荣耀 CDN", exact=int(size),
                             sha256=digest, known=1, _url=direct))
    return rows


def size_label(n):
    n = int(n)
    return f"{n/1024**3:.2f} GB" if n >= 1024**3 else f"{n/1024**2:.2f} MB" if n>=1024**2 else f"{n/1024:.1f} KB"


def slim(name):
    return re.sub(r"[\s_-]+", "", name.casefold().replace("一加","oneplus").replace("真我","realme")).replace("realmerealme","realme")


def vivo_catalog(brand, load, refresh=False):
    data = json.loads(shared(VIVO+"catalog.json", load, refresh))
    for d in data["devices"]:
        if brand not in [x.lower() for x in d.get("brands", [d.get("brand","")])]:
            continue
        if not re.fullmatch(r"[\w.+-]{1,180}", d["id"]) or not re.fullmatch(r"catalog/device-[a-f0-9]{12,64}\.json",d["detailFile"]):
            continue
        if d.get("pkgCount",0) > 0:
            yield d


def vivo_rows(path, load):
    brand = V.vendor(path)
    ident = path.split("/")[-1]
    d = next((d for d in vivo_catalog(brand,load) if d["id"]==ident), None)
    if not d:
        raise ValueError("机型目录已更新，请刷新后重选")
    details = json.loads(load(VIVO+d["detailFile"]))
    if details["id"] != ident:
        raise ValueError("机型详情与所选机型不匹配")
    rows = {}
    for ver in details["versions"]:
        for p in ver["packages"]:
            url = p.get("download_url","")
            if not V.direct(url,brand):
                continue
            file = urlsplit(url).path.rsplit("/",1)[-1]
            if p.get("filename") and file != p["filename"]:
                continue
            meta, check = p.get("meta") or {}, p.get("verification") or {}
            digest = meta.get("pkSha256") or ""
            size = str(p.get("file_size_bytes") or "")
            if not size.isdigit() or not int(size):
                continue
            full = p.get("type")=="full" and not check.get("pre_version") and check.get("archive_type")!="patch"
            version = p.get("update_version") or ver["version"]
            base = p.get("base_version") or check.get("pre_version") or "未标明"
            origin = p.get("query_country") or ""
            desc = [p.get("codename") or p.get("device_model"), p.get("origin_os") or meta.get("osVer")]
            if origin:
                desc.append("索引地区 "+AREA.get(origin,origin))
            if not full:
                desc.append("起始版本 "+base)
            row = dict(page=path, file=file, brand=brand, kind="recovery" if full else "ota",
                       version=version, channel=" · ".join(filter(None,desc)), android=meta.get("ardVer") or "",
                       date=ver.get("packageDate") or "—", size=size_label(size), exact=int(size),
                       origin="vivo OTA", known=1, _url=url, link_id=V.uid(url))
            if re.fullmatch("[a-fA-F0-9]{64}",digest):
                row["sha256"] = digest.lower()
            rows[file] = row
    return sorted(rows.values(),key=lambda r:(r["date"],r["kind"]=="recovery"), reverse=True)


def harmony(load, refresh=False):
    groups = {}
    for section in shared(HUAWEI,load,refresh).split("\n## "):
        heading = re.match(r"HUAWEI (.+?)（([A-Z0-9-]+)，HarmonyOS ([0-9.]+)",section)
        if not heading:
            continue
        model, code, ver = heading.groups()
        key = "@huawei/harmony/"+code
        rows = groups.setdefault(key, ("华为 "+model+" "+code,[]))[1]
        for line in section.splitlines():
            if not line.startswith("| update"):
                continue
            fields = [x.strip(" \x60") for x in line.strip("|").split("|")]
            public = fields[-1]
            if len(fields)<3 or not re.fullmatch(r"[a-z0-9]+/v3/[\w-]+/full/update[\w.-]*\.zip", public):
                continue
            name = public.rsplit("/",1)[1]
            if name!=fields[0]:
                continue
            size = fields[1].replace(",","")
            delta = name=="update_base.zip"
            part = "增量系统组件" if delta else "系统组件" if "base" in name else "地区组件" if "cust" in name else "预装组件" if "preload" in name else "升级工具组件"
            row = dict(page=key, brand="huawei", file=f"{code}_{ver}_{name}", version=ver,
                       kind="ota" if delta else "component", android="", channel="HarmonyOS · "+part+" · 非独立整包",
                       size=size_label(size) if size.isdigit() else fields[1], date="—", origin="华为 CDN",
                       known=1,_url=HUA_CDN+public)
            if size.isdigit():
                row["exact"] = int(size)
            if len(fields)==4 and re.fullmatch("[a-f0-9]{64}", fields[2]):
                row["sha256"] = fields[2]
            rows.append(row)
    return groups


def plus_catalog(brand, load, refresh=False):
    groups = {}
    tree = json.loads(shared(TREE,load,refresh))
    if tree.get("truncated"):
        raise ValueError("补充目录返回不完整")
    for entry in tree["tree"]:
        path = entry.get("path","")
        if not path.startswith("links/") or path.count("/")!=2 or not path.endswith(".txt"):
            continue
        _, folder, ver = path.split("/")
        if not re.fullmatch(r"[\w .()+-]{1,90}",folder) or not re.fullmatch(r"[\w .()+-]{1,140}\.txt",ver):
            continue
        if not folder.lower().startswith({"oneplus":("oneplus","一加"), "oppo":("oppo",), "realme":("真我","realme")}[brand]):
            continue
        model = re.sub(r"\s*\((?:GLO|IN|EU|NA|CN|EEA)\)$","",folder)
        title = re.sub(r"^(一加|OnePlus)\s*","一加 ",model,flags=re.I)
        normalized = slim(model)
        key = f"@{brand}/links/{V.uid(normalized)}"
        group = groups.setdefault(normalized,(key,title,[]))
        match = re.search(r"\((GLO|IN|EU|NA|CN|EEA)\)$",folder)
        area = AREA[match[1]] if match else "国行" if "(CN" in ver else "未标地区"
        item = f"@{brand}/raw/{folder}/{ver}"
        base = re.sub("[^a-zA-Z0-9._+-]+","-",ver[:-4])[:66].strip("-")
        group[2].append(dict(page=item,version=ver[:-4],file=f"{brand}-{base}-{V.uid(item)}.zip",
                            brand=brand,region=area,kind="recovery",date="—",android="",size="待探测",
                            channel="补充目录 · "+area,origin="oplusrom"))
    return groups


def stock_models(load, refresh=False):
    """从实机型号表读取地区，版本列须与厂商链接中的文件名完全相符。"""
    result = {}
    doc = BeautifulSoup(shared(STOCK,load,refresh),"html.parser")
    for tr in doc.select("tr"):
        fields = [td.get_text(strip=True) for td in tr.select("td")]
        anchor = tr.select_one("a[href]")
        if len(fields)!=7 or not anchor:
            continue
        _, model, codes, version, region, stamp, _ = fields
        url = re.sub("^http://rms01[.]realme[.]net/","https://rms01.realme.net/",anchor["href"])
        match = re.match(r"(RMX\d{4})",version)
        if (not match or match[1] not in re.findall(r"RMX\d+",codes)
                or not url.startswith("https://rms01.realme.net/SW/") or not V.direct(url,"realme")
                or urlsplit(url).path.rsplit("/",1)[-1]!=version+".zip"):
            continue
        areas=[]
        for value in re.findall("[A-Z]{2,4}",region):
            iso = "gb" if value=="UKGB" else value.lower()
            name = V.REGIONS.get(iso, value)
            if name not in areas:
                areas.append(name)
        page = "@realme/stock/"+match[1]
        group = result.setdefault(page,{"name":"真我 "+model+" · "+match[1],"rows":[]})
        date = "-".join(reversed(stamp.split("/"))) if re.fullmatch(r"\d\d/\d\d/\d{4}",stamp) else "—"
        group["rows"].append(dict(page=page,brand="realme",file="realme-"+version+".zip",
            version=version,android="",channel="原厂存档 · "+"、".join(areas),region=areas[0] if len(areas)==1 else "多地区",
            markets=areas,kind="archive",origin="Realme Firmware",size="待探测",date=date,known=1,_url=url))
    return result


def extra_index(brand, load):
    if brand in V.MOBILE:
        groups = {}
        for d in sorted(vivo_catalog(brand,load,True), key=lambda d: d["region"]!="china"):
            key = slim(d["label"])
            device = groups.setdefault(key,dict(name=d["label"],code=brand+":"+key,
                                                display="vivo OTA",regions=[],aliases=[]))
            device["aliases"].extend([d.get("publicModel") or "",*d.get("codenames",[])])
            append_region(device,dict(page=f"@{brand}/ota/{d['id']}",name=AREA.get(d["region"],d["region"])))
        return list(groups.values())
    if brand=="honor":
        return [dict(name=name, code="honor:"+code, display="荣耀 CDN",
                     regions=[dict(page="@honor/magic/"+code, name=area+" · MagicOS")])
                for code,(name,area,_) in MAGIC.items()]
    if brand=="huawei":
        return [dict(name=name,code=key,display="华为 CDN",regions=[dict(name="国行 · HarmonyOS", page=key)])
                for key,(name,rows) in harmony(load,True).items() if rows]
    if brand in V.PLUS:
        return [dict(name=name,code=key,display="oplusrom",regions=[dict(page=key,name="多地区")])
                for key,name,rows in plus_catalog(brand,load,True).values()]
    return []


def append_region(model, region):
    old = next((r for r in model["regions"] if r["name"]==region["name"]), None)
    if old is None:
        model["regions"].append(region)
        return
    for page in [region["page"], *region.get("also",[])]:
        if page!=old["page"] and page not in old.get("also",[]):
            old.setdefault("also",[]).append(page)


def combine(brand, base, additional):
    if brand in V.PLUS:
        ids = {slim(m["name"]) for m in base}
        return base+[m for m in additional if slim(m["name"]) not in ids]
    models = {slim(m["name"]):m for m in additional}
    for m in base:
        key = slim(m["name"])
        if m["display"]=="第三方存档" and brand in V.MOBILE:
            # 仅在商品名和硬件代号都吻合时，才将第三方存档归入 OTA 机型。
            suffix = re.search(r"(pd[0-9]+[a-z]*)$",key)
            if suffix and key[:suffix.start()] in models:
                other = models[key[:suffix.start()]]
                if any(slim(c).removesuffix("ex")==suffix[1] for c in other.get("aliases",[])):
                    key = key[:suffix.start()]
        dest = models.get(key)
        if not dest:
            models[key]=m
            continue
        for r in m["regions"]:
            append_region(dest,r)
    return list(models.values())


def version_key(row):
    # 官网会给版本加机型前缀，OTA 索引单独提供机型。只剥离文件名中也有的前缀。
    version = row["version"]
    if row.get("brand") in V.MOBILE and row["file"].startswith(version+"-update"):
        return re.sub(r"^PD[A-Za-z0-9]+_(?:EX_)?[A-Z]_(?=\d)", "", version)
    return version


def unified_versions(records):
    """统一目录的展示行始终保留路由源键。不同来源的校验值冲突时绝不拼接。"""
    rows, origins = [], {}
    for record in records:
        for r in record["data"]:
            row = dict(r)
            file = row["file"]
            previous = origins.get(file)
            if previous:
                if (version_key(row)!=version_key(previous) or
                        any(row.get(k) and previous.get(k) and row[k]!=previous[k]
                            for k in ("sha256","exact","kind","brand")) or row.get("drive")!=previous.get("drive")):
                    raise ValueError("多个来源对同名文件的标识不一致，请核对来源")
                if previous.get("date")=="—":
                    previous["date"] = row["date"]
                if (row["page"]!=previous["page"] and row.get("link_id")
                        and row["link_id"]==previous.get("link_id")):
                    previous.setdefault("alternates",[]).append(row["page"])
                continue
            origins[file]=row
            rows.append(row)
    warnings = list(dict.fromkeys(r["warning"] for r in records if r.get("warning")))
    return dict(data=sorted(rows,key=lambda r:(r["date"]!="—",r["date"],r["kind"]=="recovery"),reverse=True),
                time=max(r["time"] for r in records),warning=" · ".join(warnings))


def file_routes(row, get):
    """两个目录确实指向同一 URL 时，主目录临时失效可以从备用目录重新确认。"""
    try:
        return get(row["page"],row["file"],True)
    except (ValueError,OSError):
        for key in row.get("alternates",[]):
            if V.vendor(key)!=V.vendor(row["page"]) or not row.get("link_id"):
                continue
            try:
                record = get(key,row["file"],True)
            except (ValueError,OSError):
                continue
            for url in record["data"].get("urls",[]):
                if V.uid(url)==row["link_id"]:
                    return dict(record,data=dict(urls=[url],sha256=row.get("sha256"),exact=row.get("exact")))
        raise


def extra_url(key):
    b,*parts = key[1:].split("/")
    if len(parts)==2 and parts[0]=="ota" and b in V.MOBILE and re.fullmatch(r"[\w.+-]{1,180}",parts[1]):
        return VIVO+"#"+quote(parts[1],safe="")
    if len(parts)==2 and parts[0]=="stock" and b=="realme" and re.fullmatch("RMX[0-9]{4}",parts[1]):
        return STOCK
    if len(parts)==2 and parts[0]=="magic" and b=="honor" and parts[1] in MAGIC:
        return manifest(MAGIC[parts[1]][2][0][0])
    if len(parts)==2 and parts[0]=="harmony" and b=="huawei" and re.fullmatch(r"[A-Z0-9-]{3,30}",parts[1]):
        return HUAWEI
    if len(parts)==2 and parts[0]=="links" and b in V.PLUS and re.fullmatch("[a-f0-9]{12}",parts[1]):
        return TREE
    if len(parts)==3 and parts[0]=="raw" and b in V.PLUS and parts[2].endswith(".txt"):
        return RAW+"/".join(quote(V.slug(x), safe="") for x in parts[1:])
    return None


def extra_data(key, filename, load):
    b = V.vendor(key)
    mode = key.split("/")[1]
    if mode=="raw":
        if not filename.endswith("-"+V.uid(key)+".zip"):
            raise ValueError("所选文件与版本不符")
        text = load(extra_url(key))
        links = re.findall(r"https://[^\s]+",text)
        return V.plus_links(key,"\n".join("[官方链接]("+url+")" for url in links)), {}
    if mode=="links":
        rows = next((rows for k,_,rows in plus_catalog(b,load).values() if k==key),[])
    elif mode=="stock":
        rows = stock_models(load).get(key,{}).get("rows",[])
    elif mode=="magic":
        rows = magic_rows(key,load)
    elif mode=="ota":
        rows = vivo_rows(key,load)
    else:
        rows = harmony(load).get(key,("",[]))[1]
    if not rows:
        raise ValueError("未取得此机型的版本，请刷新目录")
    if filename:
        entry = next((r for r in rows if r["file"]==filename and "_url" in r),None)
        if not entry:
            raise ValueError("当前目录已移除该固件，请刷新后重新选择")
        return dict(urls=[entry["_url"]],sha256=entry.get("sha256"),exact=entry.get("exact")), {}
    return [{k:v for k,v in row.items() if not k.startswith("_")} for row in rows], {}


def public_id(url):
    parsed = urlsplit(url)
    if parsed.scheme!="https" or parsed.netloc!="drive.google.com":
        return None
    match = re.fullmatch(r"/file/d/([\w-]{18,100})(?:/view)?/?",parsed.path)
    if match:
        return match[1]
    if parsed.path in ("/open","/uc"):
        ids = parse_qs(parsed.query).get("id",[])
        if len(ids)==1 and re.fullmatch(r"[\w-]{18,100}",ids[0]):
            return ids[0]
    return None


def drive_url(file_id):
    return DRIVE+"?export=download&id="+file_id


def is_drive(url):
    p = urlsplit(url)
    fields = parse_qs(p.query)
    return (url.split("?",1)[0]==DRIVE and set(fields) <= {"id","export","confirm","uuid"}
            and all(len(vals)==1 for vals in fields.values()) and fields.get("export")==["download"]
            and bool(re.fullmatch(r"[\w-]{18,100}",fields.get("id",[""])[0])))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        raise ValueError("网盘要求登录或跳转，未取得公开文件")


def resolve_public(url, filename, fetch=None):
    """只读取公开下载响应。返回原址或等待用户确认的表单地址，不提交表单。"""
    if not is_drive(url):
        raise ValueError("网盘地址无效")
    if fetch is None:
        def fetch(link):
            req = Request(link, headers={"Range":"bytes=0-1", "Accept-Encoding":"identity"})
            with build_opener(NoRedirect()).open(req,timeout=12) as resp:
                if resp.status==206:
                    served = resp.headers.get_filename()
                    if served and served!=filename:
                        raise ValueError("网盘文件名与目录不一致")
                    if (re.fullmatch(r"bytes 0-1/[1-9]\d*",resp.headers.get("Content-Range",""))
                            and resp.read(2)==b"PK"):
                        return None
                    raise ValueError("网盘分片不完整")
                if "text/html" not in resp.headers.get("Content-Type",""):
                    raise ValueError("网盘没有提供有效分段")
                return resp.read(80000).decode("utf8","replace")
    html = fetch(url)
    if html is None:
        return url
    doc = BeautifulSoup(html,"html.parser")
    form = doc.select_one('form[action="https://drive.usercontent.google.com/download"]')
    if not form or form.get("method","").lower()!="get" or not any(a.get_text(strip=True)==filename for a in doc.select("a")):
        raise ValueError("网盘文件名已变更、配额不足或需要登录，请回到来源页核对")
    fields = {i["name"]:i.get("value","") for i in form.select('input[type="hidden"][name]')}
    target = DRIVE+"?"+urlencode(fields)
    if (not is_drive(target) or fields.get("id")!=parse_qs(urlsplit(url).query)["id"][0]
            or not fields.get("confirm")):
        raise ValueError("公开文件确认页已发生变化")
    return target
