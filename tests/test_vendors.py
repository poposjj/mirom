"""离线检查各品牌的资源解析、下载策略与实际分发的目录快照。"""
import json
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import adaptive
import mirom as M
import vendors as V


class VendorTests(unittest.TestCase):
    def test_directory_isolation(self):
        for key in ["@oneplus/..", "@oppo/a%2fb", "@vivo/zz/42", "@iqoo/archive/huawei-7", "@honor/archive/huawei-p30"]:
            with self.assertRaises(ValueError, msg=key):
                V.source_url(key)
        self.assertEqual(V.source_url("@vivo/in/214"),
                         "https://www.vivo.com/in/support/upgradePackageData?id=214")

    def test_release_filter(self):
        models = V.plus_index("oneplus", '<a href="/OnePlus_Roms/一加OnePlus 13/">13</a>')
        self.assertEqual(models[0]["name"], "一加 13")
        rows = V.plus_rows(models[0]["regions"][0]["page"],
                           '<a href="ColorOS PJZ110_15(CN01)/">2025-02-01</a>'
                           '<a href="ColorOS ROOT_15/">test</a>'
                           '<a href="ColorOS PJZ110_17(CN01)/">2026-04-01</a>')
        self.assertEqual([r["version"] for r in rows], ["PJZ110_17(CN01)", "PJZ110_15(CN01)"])
        self.assertEqual(rows[0]["region"], "国行")
        self.assertNotEqual(rows[0]["file"], rows[1]["file"])
        with self.assertRaises(ValueError):
            V.load_vendor(rows[0]["page"], rows[1]["file"], lambda url: "")

    def test_direct_and_qualification(self):
        page = "@oppo/A15/ColorOS15"
        url = "https://cdn.allawnfs.com/update.zip"
        link = "[官方链接](" + url + ")"
        self.assertEqual(V.plus_links(page, link*2)["urls"], [url])
        self.assertTrue(V.plus_links(page, link+link.replace("update","base"))["external"])
        self.assertTrue(V.plus_links(page, "[官方链接](https://ota.allawntech.com/downloadCheck)")["external"])
        for wrong in ["http://cdn.allawnfs.com/a.zip", "https://cdn.allawnfs.com.e.test/a.zip",
                      "https://host@cdn.allawnfs.com/a.zip", "https://cdn.allawnfs.com/a.html",
                      "https://cdn.allawnfs.com/../abc.zip", "https://cdn.allawnfs.com/a.zip#part"]:
            self.assertFalse(V.direct(wrong, "oppo"), wrong)
        with self.assertRaises(ValueError):
            M.listed_mirrors([url,url.replace("update","different")], "oppo-123.zip", "oppo")

    def test_mobile_replacement_and_empty(self):
        link = "https://in-sysup-txdl.vivoglobal.com/PD2309F-update-full_1707035085.zip"
        page = "@vivo/in/214"
        html = f'<div class="msg"><h2><i>15.2.8</i></h2><a class="download" href="{link}">zip</a></div>'
        rows, _ = V.load_vendor(page, load=lambda url:html)
        self.assertEqual(rows[0]["version"], "15.2.8")
        self.assertNotIn("link", rows[0])
        self.assertIsNone(M._expected_digest(SimpleNamespace(catalog_brand="vivo", md5=None), rows[0]))
        with self.assertRaises(ValueError):
            V.load_vendor(page, rows[0]["file"], lambda url:html.replace("2309","2400"))
        rows, _ = V.load_vendor("@iqoo/in/32", load=lambda url:"<html></html>")
        self.assertTrue(rows[0]["external"])

    def test_archives(self):
        xml = "<loc>https://huaweistockrom.com/honor-90-5g-rea-nx9/</loc>"
        self.assertEqual(V.archive_index("huawei",xml), [])
        page = V.archive_index("honor",xml)[0]["regions"][0]["page"]
        rows = V.archive_rows(page,"File Name: Honor_8.0.0.210_C10.zip File Size: 5.94 GB")
        self.assertTrue(rows[0]["external"])
        self.assertEqual(rows[0]["version"],"8.0.0.210")
        with self.assertRaises(ValueError):
            V.load_vendor(page, rows[0]["file"], lambda url:"")

    def test_binary_range_exception(self):
        headers = {"Content-Type":"application/zip", "Content-Encoding":"UTF-8",
                   "Content-Transfer-Encoding":"binary", "Content-Range":"bytes 0-1/100", "Content-Length":"2"}
        resp = SimpleNamespace(status=206, getheader=headers.get)
        for brand in V.PLUS:
            self.assertEqual(M._validate_range(resp,0,1,brand=brand),100)
        for brand in (None, "vivo", "xiaomi"):
            with self.assertRaises(M.RangeError):
                M._validate_range(resp,0,1,brand=brand)
        for field, bad in (("Content-Length","3"),("Content-Encoding","gzip"),
                           ("Content-Range","bytes 0-2/100"),("Content-Type","text/html"),
                           ("Content-Transfer-Encoding","text")):
            orig = headers[field]
            headers[field] = bad
            with self.assertRaises(M.RangeError):
                M._validate_range(resp,0,1,brand="oppo")
            headers[field] = orig

    def test_vendor_concurrency(self):
        for brand, tag, start, count in (("oppo",None,2,1),("realme",'"B"',2,1),
                                         ("oneplus",'"A"',4,2),(None,'"A"',8,2)):
            pairs = [(dict(tag=str(i),path="/file.zip",brand=brand),
                      dict(tag=str(i),size=100,ttfb_ms=i,connect_ms=1,prefix=b"PK",validator=v))
                     for i,v in enumerate(['"A"',tag])]
            plan = adaptive.AdaptivePlan(pairs,None,dict(probe=[r for m,r in pairs]),None,{})
            self.assertEqual(len(plan.sources),count)
            self.assertEqual(plan.initial,start)

    def test_shipped_data(self):
        data = json.loads((ROOT / "web/vendors.json").read_text(encoding="utf8"))
        for b in V.SOURCES:
            models = data["@"+b]["data"]
            self.assertTrue(models)
            self.assertEqual(len({d["code"] for d in models}),len(models))
            for model in models:
                for region in model["regions"]:
                    self.assertEqual(V.vendor(region["page"]),b)
                    self.assertTrue(V.safe_page(V.source_url(region["page"])))
        for key, record in data.items():
            if "|" in key and record["data"].get("urls"):
                page, file = key.split("|",1)
                urls = record["data"]["urls"]
                self.assertTrue(all("?" not in u or (record["data"].get("drive") and "confirm=" not in u) for u in urls))
                self.assertEqual(len(V.mirrors(urls,file,V.vendor(page))),len(urls))


if __name__ == "__main__":
    unittest.main(verbosity=2)
