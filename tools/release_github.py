# -*- coding: utf-8 -*-
"""
把打包好的 dist\\白熊下载器 制作成安装程序并发布到 GitHub Releases。

源码放在仓库，Windows 程序和 SHA-256 校验文件随 Release 发布。

用法:
  set GH_TOKEN=github_pat_xxx
  python tools/release_github.py             # 制作并发布当前正式版安装包
  python tools/release_github.py --no-upload  # 只制作安装包，不上传
"""
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from build import build_installer

_HERE0 = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE0)
from _console import force_utf8      # noqa: E402

force_utf8()          # 英文版 Windows 上中文输出会崩, 见 _console.py

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = "poposjj/WhiteBear-Downloader"
sys.path.insert(0, ROOT)
from mirom import BETA_NUMBER, VERSION
BETA = "--beta" in sys.argv
TAG = "v" + VERSION + (f"-beta.{BETA_NUMBER}" if BETA else "")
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


def upload_asset(rel, path):
    """保留已有附件，仅上传新文件。"""
    name = os.path.basename(path)
    size = os.path.getsize(path)
    upload_url = rel["upload_url"]
    if any(a.get("name")==name for a in rel.get("assets",[]) or []):
        raise SystemExit("同名附件已存在，保留原件，请使用新的版本标签")
    url = upload_url.replace("{?name,label}", "?name=%s" % urllib.parse.quote(name))
    print("  上传 %s (%.1f MB)..." % (name, size / 1048576.0))
    t0 = time.time()
    with open(path, "rb") as f:
        data = f.read()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Authorization", "Bearer " + tok())
    req.add_header("Content-Type", "application/octet-stream" if name.endswith(".exe") else "text/plain")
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
    if BETA != bool(BETA_NUMBER):
        raise SystemExit("版本通道不匹配。测试版使用 --beta，正式版不带该参数")
    package = str(build_installer())
    if "--no-upload" in sys.argv:
        print("\n  [--no-upload] 已生成: %s" % package)
        return 0

    print("\n  创建 Release %s ..." % TAG)
    from pathlib import Path
    changelog = (Path(ROOT) / "CHANGELOG.md").read_text(encoding="utf-8")
    section = changelog.partition("## [" + VERSION + "]")[2]
    body = section.partition("\n## [")[0].strip()
    if not body:
        raise SystemExit("缺少当前版本的更新日志")
    try:
        rel = call("POST", "/repos/%s/releases" % REPO, {
            "tag_name": TAG,
            "name": "白熊下载器 " + VERSION + (f" Beta {BETA_NUMBER}" if BETA else ""),
            "body": body,
            "draft": False,
            "prerelease": BETA,
        })
        print("  已创建: %s" % rel["html_url"])
    except RuntimeError as e:
        if "422" not in str(e):
            raise
        rel = call("GET", "/repos/%s/releases/tags/%s" % (REPO, TAG))
        print("  Release 已存在, 复用它: %s" % rel["html_url"])

    if bool(rel.get("prerelease"))!=BETA:
        raise SystemExit("目标发布通道不一致")
    checksum = Path(package+".sha256")
    digest = hashlib.sha256()
    with open(package,"rb") as src:
        for block in iter(lambda:src.read(1024*1024),b""):
            digest.update(block)
    checksum.write_text(f"{digest.hexdigest()}  {Path(package).name}\n",encoding="utf8")
    upload_asset(rel,package)
    upload_asset(rel,str(checksum))
    print("\n" + "=" * 62)
    print("  完成!  https://github.com/%s/releases" % REPO)
    print("=" * 62)
    return 0


if __name__ == "__main__":
    import urllib.parse
    sys.exit(main())
