# -*- coding: utf-8 -*-
"""
把打包好的 dist\\mirom 压成 zip 并发布到 GitHub Releases。

为什么二进制不发进仓库:
  dist\\mirom 有 373 个文件 / 156 MB。放进 git 会让仓库永久背着一个巨大的历史,
  而且 GitHub 对单文件有 100MB 硬限制。正确做法是: 源码进仓库, 成品进 Releases。

用法:
  set GH_TOKEN=github_pat_xxx
  python tools/release_github.py            # 打包并发布 v2.0.0
  python tools/release_github.py --no-upload  # 只压 zip, 不上传
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
import zipfile

_HERE0 = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE0)
from _console import force_utf8      # noqa: E402

force_utf8()          # 英文版 Windows 上中文输出会崩, 见 _console.py

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist", "mirom")
REPO = "poposjj/mirom"
sys.path.insert(0, ROOT)
from mirom import VERSION
TAG = "v" + VERSION
API = "https://api.github.com"


def tok():
    t = os.environ.get("GH_TOKEN", "").strip()
    if not t:
        raise SystemExit("缺少环境变量 GH_TOKEN")
    return t


def call(method, path, body=None, ok=(200, 201, 204)):
    url = path if path.startswith("http") else API + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok())
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "mirom-release")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raise RuntimeError("HTTP %s: %s" % (e.code, e.read().decode("utf-8", "replace")[:300]))


def make_zip():
    if not os.path.isdir(DIST):
        raise SystemExit("先打包: %s 不存在" % DIST)
    out = os.path.join(ROOT, "dist", "mirom-%s-win64.zip" % TAG.lstrip("v"))
    print("  压缩中... (156 MB, 需要一两分钟)")
    t0 = time.time()
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for dirpath, _dirs, files in os.walk(DIST):
            for fn in files:
                fp = os.path.join(dirpath, fn)
                arc = os.path.join("mirom", os.path.relpath(fp, DIST))
                z.write(fp, arc)
                n += 1
    sz = os.path.getsize(out)
    print("  %d 个文件 -> %.1f MB (压缩率 %.0f%%), 耗时 %.0fs"
          % (n, sz / 1048576.0, sz * 100.0 / max(1, sum(
              os.path.getsize(os.path.join(dp, f))
              for dp, _d, fs in os.walk(DIST) for f in fs)), time.time() - t0))
    return out


def upload_asset(rel, path):
    """
    上传（或替换）附件。

    ★ 必须处理"同名附件已存在": 版本号不变、只是重新构建时, 附件名是一样的,
      GitHub 会直接返回 422 already_exists。所以要先删掉旧的那个再传 ——
      删了再传才有更新效果, 否则用户下到的还是上一版 exe。
    """
    name = os.path.basename(path)
    size = os.path.getsize(path)
    upload_url = rel["upload_url"]

    # 先清掉同名旧附件
    for a in rel.get("assets", []) or []:
        if a.get("name") == name:
            print("  替换已存在的附件: %s (旧 %d 字节)" % (name, a.get("size", 0)))
            call("DELETE", "/repos/%s/releases/assets/%d" % (REPO, a["id"]),
                 ok=(200, 204))

    url = upload_url.replace("{?name,label}", "?name=%s" % urllib.parse.quote(name))
    print("  上传 %s (%.1f MB)..." % (name, size / 1048576.0))
    t0 = time.time()
    with open(path, "rb") as f:
        data = f.read()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Authorization", "Bearer " + tok())
    req.add_header("Content-Type", "application/zip")
    req.add_header("Content-Length", str(size))
    req.add_header("User-Agent", "mirom-release")
    try:
        with urllib.request.urlopen(req, timeout=1800) as r:
            j = json.loads(r.read())
        print("    完成: %s  (%.0fs, %.1f MB/s)"
              % (j.get("browser_download_url"), time.time() - t0,
                 size / 1048576.0 / max(0.1, time.time() - t0)))
        return j
    except urllib.error.HTTPError as e:
        raise RuntimeError("HTTP %s: %s" % (e.code, e.read().decode("utf-8", "replace")[:300]))


def main():
    import urllib.parse                    # noqa: F401  (upload_asset 里用到)
    globals()["urllib"].parse = urllib.parse

    if "--help" in sys.argv:
        print(__doc__)
        return 0
    zip_path = make_zip()
    if "--no-upload" in sys.argv:
        print("\n  [--no-upload] 已生成: %s" % zip_path)
        return 0

    print("\n  创建 Release %s ..." % TAG)
    body = """## mirom %s

- 支持 HyperOS 完整包、增量包和线刷包的 MD5 前缀，也可输入完整的 32 位 MD5。
- 修正同名文件处理、续传、校验失败重试、手动并发和低速限流。
- 探测与写入均校验返回范围。小包减少重复测速。
- 同步菜单、按钮和快捷键状态，区分测速、下载、校验和取消结果。

Windows 64 位用户请解压整个 mirom-%s-win64.zip，保留 _internal 文件夹。
请粘贴公开的 ROM 文件直链。实际速度取决于线路、服务器响应和本地磁盘。

[使用说明](https://github.com/poposjj/mirom#readme)
""" % (VERSION, VERSION)
    try:
        rel = call("POST", "/repos/%s/releases" % REPO, {
            "tag_name": TAG,
            "name": "mirom %s  by poposjj" % VERSION,
            "body": body,
            "draft": False,
            "prerelease": False,
        })
        print("  已创建: %s" % rel["html_url"])
    except RuntimeError as e:
        if "422" not in str(e):
            raise
        rel = call("GET", "/repos/%s/releases/tags/%s" % (REPO, TAG))
        print("  Release 已存在, 复用它: %s" % rel["html_url"])

    upload_asset(rel, zip_path)
    print("\n" + "=" * 62)
    print("  完成!  https://github.com/%s/releases" % REPO)
    print("=" * 62)
    return 0


if __name__ == "__main__":
    import urllib.parse
    sys.exit(main())
