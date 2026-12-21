"""公开目录、网盘和分段传输的离线回归。"""
from pathlib import Path
import hashlib
import json
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import adaptive
import feeds as F
import vendors as V
import mirom as M


class FeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT/"web/vendors.json").read_text(encoding="utf8"))

    def test_direct_inventory(self):
        self.assertEqual(len(V.BRANDS),10)
        for b in V.SOURCES:
            samples = [u for key,rec in self.data.items() if key.startswith("@"+b+"/") and "|" in key
                       and not rec["data"].get("drive") for u in rec["data"]["urls"]]
            self.assertTrue(samples,b)
            self.assertTrue(all(V.direct(u,b) for u in samples))
            for model in self.data["@"+b]["data"]:
                regions = model["regions"]
                self.assertEqual(len(set(r["name"] for r in regions)),len(regions))
                for r in regions:
                    for key in r.get("also",[]):
                        self.assertEqual(V.vendor(key),b)
                        self.assertTrue(V.safe_page(V.source_url(key)))
        core = json.loads((ROOT/"web/starter.json").read_text(encoding="utf8"))["/series/"]["data"]
        for name in ("小米","红米","POCO"):
            self.assertTrue(any(name in m["name"] for m in core))

    def test_country_discovery(self):
        areas,ok = V.locales("vivo",lambda url:"".join(
            '<a class="vep-country-link" data-code="'+code+'"></a>'
            for code in ("bh/ar","bh/en","cn","PT","../../","sa/en")))
        self.assertTrue(ok)
        self.assertEqual(areas["bh"],"bh-en")
        self.assertEqual(areas["pt"],"pt")
        self.assertNotIn("cn",areas)
        self.assertNotIn("..",areas)
        self.assertEqual(V.source_url("@vivo/sa-en/42"),
                         "https://www.vivo.com/sa/en/support/upgradePackageData?id=42")
        self.assertEqual(V.region_name("sa-en"),"沙特阿拉伯")
        self.assertGreater(len({r["name"] for m in self.data["@vivo"]["data"] for r in m["regions"]}),60)

    def test_duplicate_official_ota_and_fallback(self):
        keys = ["@vivo/ota/india-vivo-X100","@vivo/in/214"]
        records = [self.data[k] for k in keys]
        result = F.unified_versions(records)["data"]
        self.assertEqual(len(result),len({r["file"] for r in result}))
        row = next(r for r in result if r.get("alternates"))
        self.assertEqual(row["alternates"],keys[1:])
        self.assertNotEqual(row["date"],"—")

        def fallback(key,name,fresh):
            self.assertTrue(fresh)
            if key==keys[0]:
                raise OSError("offline")
            return self.data[key+"|"+name]

        self.assertEqual(F.file_routes(row,fallback)["data"]["exact"],row["exact"])
        with self.assertRaises(OSError):
            F.file_routes(dict(row,link_id="changed"),fallback)
        with self.assertRaises(ValueError):
            F.unified_versions([records[0],dict(data=[dict(row,exact=2)],time=1)])

    def test_ota_update_and_patch(self):
        url="https://sysuptxdl.vivo.com.cn/upgrade/oem/files/12345678901234.zip"
        device=dict(id="new-vivo-X", brand="vivo",detailFile="catalog/device-1234567890ac.json",pkgCount=1)
        package=dict(download_url=url,type="full",file_size_bytes=42,meta={"pkSha256":"a"*64},
                     verification={"archive_type":"patch","pre_version":"12.1.1"})
        def load(u):
            if u==F.VIVO+"catalog.json":
                return json.dumps(dict(devices=[device]))
            self.assertEqual(u,F.VIVO+device["detailFile"])
            return json.dumps(dict(id=device["id"],versions=[dict(version="15",packages=[package])]))
        key="@vivo/ota/"+device["id"]
        row=V.load_vendor(key,load=load)[0][0]
        self.assertEqual(row["sha256"],"a"*64)
        self.assertIn("12.1.1",row["channel"])
        self.assertEqual(row["kind"],"ota")
        device["detailFile"]="catalog/device-abcdef123456.json"
        self.assertEqual(V.load_vendor(key,row["file"],load)[0]["urls"],[url])
        package["download_url"]=url.replace("123456","999999")
        with self.assertRaises(ValueError):
            V.load_vendor(key,row["file"],load)

    def test_honor_xml(self):
        key="@honor/magic/MAP-AN10"
        name="update_full_base.zip"
        xml=("<root><packageType>full</packageType><packageSolution>base</packageSolution>"
             f"<files><file><spath>{name}</spath><dpath>{name}</dpath>"
             f"<size>64</size><sha256>{'A'*64}</sha256></file></files></root>")
        rows=V.load_vendor(key,load=lambda u:xml)[0]
        self.assertEqual(len(rows),1)
        data=V.load_vendor(key,rows[0]["file"],lambda u:xml)[0]
        self.assertTrue(V.direct(data["urls"][0],"honor"))
        self.assertEqual(data["sha256"],"a"*64)
        self.assertEqual(data["exact"],64)
        for wrong in (xml.replace(name,"../"+name),xml.replace("A"*64,""),"<html>",xml.replace("full<","delta<")):
            with self.assertRaises(ValueError):
                V.load_vendor(key,load=lambda u,wrong=wrong:wrong)

    def test_drive_blocks(self):
        fid = "aB1_"*7
        for link in ("file/d/"+fid+"/view?usp=sharing","open?id="+fid,"uc?export=download&id="+fid):
            page = ('File Name: A_device.zip File Size: 5.2 GB <a href="https://drive.google.com/'+link+
                    '">Public</a> File Name: B_device.zip File Size: 1 GB Premium')
            rows = V.archive_rows("@honor/archive/honor-model",page)
            self.assertEqual(rows[0]["drive"],fid)
            self.assertTrue(rows[1]["external"])
            self.assertNotIn("drive",rows[1])
        self.assertIsNone(F.public_id("https://example.net/open?id="+fid))

    def test_drive_public_only(self):
        fid = "ab3_"*6
        url = F.drive_url(fid)
        self.assertEqual(F.resolve_public(url,"test.zip",lambda _:None),url)
        page = (f'<a>test.zip</a><form action="{F.DRIVE}" method="get">'+
                "".join(f'<input type="hidden" name="{k}" value="{v}">' for k,v in
                        dict(id=fid,export="download",confirm="yes").items())+"</form>")
        target = F.resolve_public(url,"test.zip",lambda _:page)
        self.assertNotEqual(target,url)
        self.assertTrue(F.is_drive(target))
        self.assertEqual(V.mirrors([target],"test.zip","honor")[0]["tag"],"archive")
        for wrong in (page.replace(fid,"x"*24),page.replace("test.zip","old.zip"),
                      page.replace(F.DRIVE,"https://example.net"),"<html>Quota exceeded</html>"):
            with self.assertRaises(ValueError):
                F.resolve_public(url,"test.zip",lambda _,wrong=wrong:wrong)
        response = SimpleNamespace(status=200,getheader={"Content-Type":"text/html"}.get)
        with self.assertRaisesRegex(M.RangeError,"配额"):
            M._validate_range(response,0,1,brand="iqoo")

    def test_cloud_backup_is_not_a_range(self):
        text = "[备用](https://pan.quark.cn/s/abcdefgh123)"
        data = V.plus_links("@oppo/A15/ColorOS15",text)
        self.assertTrue(data["external"])
        self.assertEqual(data["backup"],"https://pan.quark.cn/s/abcdefgh123")
        self.assertFalse(V.direct(data["backup"],"oppo"))
        self.assertIsNone(V.cloud_backup(text.replace(".cn/",".cn.example/")))

    def test_realme_country_matrix(self):
        rows = self.data["@realme/stock/RMX2061"]["data"]
        self.assertIn("印度",rows[0]["markets"])
        self.assertIn("泰国",rows[0]["markets"])
        self.assertTrue(rows[0]["file"].endswith(rows[0]["version"]+".zip"))

    def test_readable_start_but_inaccessible_end(self):
        mirror = dict(host="rms01.realme.net",brand="realme",tag="official",path="/SW/a.zip",referer=None)
        headers = {"Content-Range":"bytes 0-1/9999","Content-Length":"2","Content-Type":"application/zip"}
        resp = SimpleNamespace(status=206,getheader=headers.get,read=lambda n:b"PK")
        conn = SimpleNamespace(request=lambda *args,**kwargs:None,getresponse=lambda:resp,close=lambda:None)
        with patch.object(M,"http_connect",side_effect=[conn,TimeoutError("timeout")]) as connect:
            result=M.probe(mirror,metadata_only=True)
        self.assertEqual(connect.call_count,2)
        self.assertFalse(result["ok"])
        self.assertIn("尾部不可读",result["err"])
        self.assertNotIn("size",mirror)
        with patch.object(M,"http_connect",return_value=conn) as connect:
            self.assertTrue(M.probe(dict(mirror,host="cdn.allawnfs.com"),metadata_only=True)["ok"])
            self.assertEqual(connect.call_count,1)

    def test_hash_and_wrong_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"a.zip"
            p.write_bytes(b"sample")
            self.assertTrue(M.verify_digest(p,hashlib.sha256(b"sample").hexdigest())[1])
            self.assertFalse(M.verify_digest(p,"b"*64)[1])

    def test_fast_outlier_does_not_hide_matching_mirrors(self):
        mirrors = [(dict(tag=str(i),path="/test.zip"),dict(size=80,prefix=b"PK",connect_ms=1,
                    ttfb_ms=i,validator=v)) for i,v in enumerate((None,'"b"','"b"'))]
        rows={m["tag"]:{} for m,r in mirrors}
        self.assertEqual([m["tag"] for m in adaptive.compatible(mirrors,None,rows)],["1","2"])
        self.assertFalse(rows["0"]["ok"])


if __name__=="__main__":
    unittest.main(verbosity=2)
