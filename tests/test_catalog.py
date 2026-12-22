"""离线目录、续用缓存及桌面包资源回归。"""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import catalog as c
from desktop import downloads_dir, load_preferences
from launcher import check_bundle
from mirom import listed_mirrors, _agreed_size

def model(name):
    return (f'<dt><a href="/series/{name}/">机型 ({name})</a></dt>'
            f'<dd><a href="/rom/{name}-eu/">欧洲版</a>'
            f'<a href="/rom/{name}-cn/">国行版</a>'
            '<a href="https://invalid.example/rom/device/">外站</a></dd>')


V = "OS4.0.6.0.XPCCNXM"
FILE = "test-ota_full-" + V + "-user-17.0-1234567890.zip"
IMAGE = "test_images_" + V + "_test.tgz"
PAGE = "/download/test-stable-" + V + "/"
A = "https://bigota.d.miui.com/" + V + "/" + FILE + "?q=one"
B = "https://bn.d.miui.com/" + V + "/" + FILE + "?q=two"
MD5 = "1234567890abcdef1234567890abcdef"
DETAIL = f"""<dl><dt>文件名</dt><dd>{FILE}</dd><dt>MD5</dt><dd>{MD5}</dd>
<dd><a href="{A}">一</a><button onclick="window.open('{B}', '_blank')">二</button>
<a href="{A}">重复</a><a href="{B.replace(FILE, IMAGE)}">线刷</a>
<a href="{B.replace('bn.d.miui.com', 'invalid.example')}">外链</a></dd></dl>"""


class CatalogTests(unittest.TestCase):
    def test_mirror_size(self):
        self.assertEqual(_agreed_size([1, 42, 42]), 42)
        self.assertEqual(_agreed_size([10, 11]), 0)
        self.assertEqual(_agreed_size([10, 11, 12, 10]), 0)
        self.assertEqual(_agreed_size([42]), 42)

    def test_index(self):
        data = c.parse_index(model("one") * 2 + model("two"))
        self.assertEqual([x["code"] for x in data], ["one", "two"])
        self.assertEqual([r["name"] for r in data[0]["regions"]], ["国行版", "欧洲版"])

    def test_versions(self):
        html = "".join(f'<table><tr><td>a</td><td>b</td><td>c</td><td>{V}</td>'
                       f'<td>17</td><td>1 GB</td><td>2026-01-01</td></tr></table>'
                       f'<p>{file} <a href="{PAGE}">下载</a></p>' for file in (IMAGE, FILE, FILE))
        self.assertEqual([(v["file"], v["kind"]) for v in c.parse_versions(html)],
                         [(FILE, "recovery"), (IMAGE, "fastboot")])

    def test_routes(self):
        record = c.parse_routes(DETAIL, FILE)
        self.assertEqual(record, dict(urls=[A, B], md5=MD5))
        self.assertIsNone(c.parse_routes(DETAIL, IMAGE)["md5"])
        lines = listed_mirrors(record["urls"], FILE)
        self.assertEqual([line["path"].split("?")[-1] for line in lines], ["q=one", "q=two"])
        with self.assertRaises(ValueError):
            listed_mirrors([A.replace("bigota.d.miui.com", "invalid.example")], FILE)

    def test_new_models_and_cache(self):
        old = model("one") + model("two")
        loader = Mock(side_effect=[(old, {"etag": "old"}), (None, {}),
                                   (old + model("three"), {"etag": "new"}),
                                   (model("one"), {}), OSError("offline")])
        with TemporaryDirectory() as d:
            store = c.Catalog(d, loader)
            first = store.get(c.INDEX)
            self.assertEqual(store.get(c.INDEX), first)
            self.assertEqual(loader.call_count, 1)
            self.assertEqual(store.get(c.INDEX, fresh=True)["data"], first["data"])
            self.assertEqual(loader.call_args.args[1]["etag"], "old")
            self.assertEqual(len(store.get(c.INDEX, fresh=True)["data"]), 3)
            for _ in range(2):
                stale = store.get(c.INDEX, fresh=True)
                self.assertIn("warning", stale)
                self.assertEqual(len(stale["data"]), 3)
            self.assertEqual(c.Catalog(d).cached(c.INDEX)["etag"], "new")

    def test_start_requires_fresh_routes(self):
        with TemporaryDirectory() as d:
            store = c.Catalog(d, Mock(side_effect=[(DETAIL, {}), OSError("offline")]))
            self.assertEqual(store.get(PAGE, FILE)["data"]["urls"], [A, B])
            with self.assertRaises(ValueError):
                store.get(PAGE, FILE, fresh=True)

    def test_offline_vendor_uses_only_pinned_direct_file(self):
        seed = c.read_json(Path(__file__).resolve().parents[1] / "web" / "vendors.json")
        row = next(v for key, record in seed.items() if key.startswith("@vivo/ota/china-")
                   and isinstance(record["data"], list) for v in record["data"] if v.get("sha256"))
        with TemporaryDirectory() as d, patch.object(c.vendors, "load_vendor", side_effect=TimeoutError()):
            store = c.Catalog(d)
            data = store.download_routes(row, seed)["data"]
            self.assertTrue(data["local_route"])
            self.assertEqual(data["sha256"], row["sha256"])
            self.assertEqual(data["exact"], row["exact"])
            self.assertFalse(any(c.feeds.is_drive(u) for u in data["urls"]))
            for change in (dict(sha256=None), dict(exact=1), dict(link_id="other"),
                           dict(drive="cloud"), dict(external=True)):
                with self.assertRaises(c.SourceUnavailable):
                    store.download_routes(dict(row, **change), seed)

    def test_cached_md5_requires_matching_name_and_temporary_outage(self):
        row = dict(page=PAGE, file=FILE)
        with TemporaryDirectory() as d:
            store = c.Catalog(d, Mock(side_effect=TimeoutError()))
            seed = {PAGE+FILE: dict(data=dict(urls=[A], md5=MD5))}
            self.assertEqual(store.download_routes(row, seed)["data"]["md5"], MD5)
            seed[PAGE+FILE]["data"]["md5"] = "a"*32
            with self.assertRaises(c.SourceUnavailable):
                store.download_routes(row, seed)
            seed[PAGE+FILE]["data"]["md5"] = MD5
            for failure in (ValueError("已下架"), HTTPError(A,403,"拒绝",{},None),
                            HTTPError(A,404,"下架",{},None), c.ssl.SSLError("证书无效")):
                store.loader = Mock(side_effect=failure)
                with self.assertRaises(ValueError):
                    store.download_routes(row, seed)

    def test_corrupt_settings(self):
        with TemporaryDirectory() as d:
            f = Path(d) / "preferences.json"
            for bad in ("{", "null", '{"folder":"relative","limit":-1,"favorites":42}'):
                f.write_text(bad, encoding="utf-8")
                self.assertEqual(load_preferences(f), dict(folder=downloads_dir(), limit=0, favorites=[], last="",
                                                          last_by_brand={}, favorite_info={}, brand_guide_seen=False))

    def test_incomplete_bundle(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            with self.assertRaisesRegex(FileNotFoundError, "web/index.html"):
                check_bundle(root)
            (root / "web").mkdir()
            (root / "web/index.html").touch()
            with self.assertRaisesRegex(FileNotFoundError, "web/index.html"):
                check_bundle(root)


if __name__ == "__main__":
    unittest.main(verbosity=2)
