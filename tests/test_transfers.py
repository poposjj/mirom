"""在离屏 Qt 中点击真实按钮，连接本机 HTTP 服务，验证五文件的三种提交方式。"""
from collections import Counter
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--disable-gpu"
from PySide6.QtWidgets import QApplication
from desktop import Window, load_history
from catalog import INDEX
from transfers import TransferPool
import mirom as M
import feeds


class Client:
    def __init__(self, group):
        self.group = group
        self.paused = threading.Event()
        self.stop = threading.Event()


class BudgetTests(unittest.TestCase):
    def test_group_shares(self):
        group = TransferPool(0)
        jobs = [Client(n) for n in 'aabcd']
        for j in jobs:
            group.join(j, 32, 256)
        self.assertEqual([group.budget(j)[0] for j in jobs], [4, 4, 8, 8, 8])
        for j in jobs[3:]:
            group.leave(j)
        self.assertEqual([group.budget(j)[0] for j in jobs[:3]], [8, 8, 16])
        jobs[0].paused.set()
        self.assertEqual(group.budget(jobs[1]), (16, 2))
        group.leave(jobs[2])
        self.assertEqual(group.budget(jobs[1]), (32, 1))
        jobs[0].paused.clear()
        group.join(jobs[0], 2, 8)
        self.assertEqual(group.budget(jobs[1]), (6, 2))

    def test_archive_and_direct_budgets(self):
        pool = TransferPool(0)
        cloud, direct = Client("cloud"), Client("direct")
        pool.join(cloud, 2, 256)
        pool.join(direct, 32, 256)
        for group in ("direct", "cloud"):
            direct.group = group
            self.assertEqual([pool.budget(c)[0] for c in (cloud, direct)], [2, 30])
        cloud.paused.set()
        self.assertEqual(pool.budget(direct), (32, 1))

    def test_five_independent_budgets(self):
        pool = TransferPool(0)
        clients = [Client(i) for i in range(5)]
        for c in clients:
            pool.join(c, 32, 256)
        self.assertEqual([pool.budget(c)[0] for c in clients], [7, 7, 6, 6, 6])
        for c in clients:
            c.group = 0
        for c in clients[3:]:
            pool.leave(c)
        self.assertEqual([pool.budget(c)[0] for c in clients[:3]], [11, 11, 10])

    def test_low_rate_reserves_one_connection_per_file(self):
        pool = TransferPool(1)
        clients = [Client(g) for g in "abaca"]
        for c in clients:
            pool.join(c, 2, 32)
        self.assertEqual([pool.budget(c)[0] for c in clients], [1] * 5)

    def test_rotation_and_cancellation(self):
        pool = TransferPool(1)
        a, b, c = [Client(n) for n in 'aab']
        queue = [(j, threading.Event()) for j in (a, b, c, a, c, c, c, b)]
        for j, turn in queue:
            pool._enqueue(j, turn)
        order = []
        while queue:
            ready = [(j, t) for j, t in queue if t.is_set()]
            self.assertEqual(len(ready), 1)
            j, t = ready[0]
            order.append(j)
            pool._release(j, t)
            queue.remove((j, t))
        self.assertEqual(order, [a, c, b, c, a, c, b, c])
        self.assertFalse(pool.waiters)
        a.stop.set()
        self.assertFalse(pool.consume(a, M.MB, a.stop))

    def test_shared_limit(self):
        group = TransferPool(3)
        clients = [Client(n) for n in 'aab']
        totals = Counter()
        threads = []
        start = time.monotonic()

        def use(j):
            while group.consume(j, 32768, j.stop):
                totals[j] += 32768

        for j in clients:
            t = threading.Thread(target=use, args=(j,), daemon=True)
            threads.append(t)
            t.start()
        time.sleep(1.8)
        for j in clients:
            j.stop.set()
        for t in threads:
            t.join(2)
            self.assertFalse(t.is_alive())
        speed = sum(totals.values()) / M.MB / (time.monotonic() - start)
        ratio = totals[clients[2]] / sum(totals.values())
        print("3 MB/s cap, measured %.2f MB/s, standalone share %.1f%%" % (speed, ratio*100))
        self.assertTrue(2.4 < speed < 3.06)
        self.assertTrue(.42 < ratio < .58)
        self.assertFalse(group.waiters)

    def test_bad_history(self):
        with tempfile.TemporaryDirectory() as root:
            f = Path(root) / "downloads.json"
            for data in ('{', '["x",null,{}]', '{}'):
                f.write_text(data)
                self.assertEqual(load_history(f), [])


def pump(ms=20):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(.004)


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["transfers"])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.data = {}
        cls.rows = []
        cls.pages = ["/rom/demo-cn/", "/rom/demo-global/"]
        for i in range(5):
            payload = bytes([i+61]) * (M.MB*8) + bytes([i])
            digest = hashlib.md5(payload).hexdigest()
            version = "OS4.0.%d.0.XPCCNXM" % (6-i)
            filename = "test-ota_full-" + version + "-user-17.0-" + digest[:10] + ".zip"
            cls.data[filename] = (payload, digest)
            cls.rows.append(dict(page="/download/demo-"+str(i)+"/", file=filename, version=version,
                                 kind="recovery", size="8 MB", date="2026-01-01", android="17", channel="测试版"))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.fail_files = set()
        self.requests = []
        self.bad = set()
        self.reject = set()
        self.delay = 0
        self.slow_cloud = False
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def handle(self):
                try:
                    super().handle()
                except OSError:
                    pass

            def do_GET(self):
                filename = self.path.rsplit("/", 1)[-1]
                data = owner.data[filename][0]
                start, end = map(int, self.headers["Range"][6:].split("-"))
                tag = self.headers["X-Test"]
                if filename in owner.fail_files or (tag == "bn" and filename == owner.rows[0]["file"]):
                    self.send_error(403)
                    return
                if tag == 'cdnorg' and end-start+1 > M.MB and filename in owner.reject:
                    self.send_error(503)
                    return
                if end-start+1 > M.MB:
                    time.sleep(owner.delay)
                if tag == 'bn':
                    time.sleep(.08)
                self.send_response(206)
                self.send_header("Content-Length", str(end-start+1))
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
                self.end_headers()
                owner.requests.append((filename, tag, start, end))
                if tag == "archive" and owner.slow_cloud and end > 1:
                    for offset in range(start, end+1, 128*1024):
                        self.wfile.write(data[offset:min(end+1, offset+128*1024)])
                        time.sleep(.09)
                else:
                    self.wfile.write(data[start:end+1])

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        for name, fn in (("http_connect", self.connect), ("detect_disk", lambda _: ("ssd", "SSD"))):
            p = patch.object(M, name, fn)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.shutdown)
        self.show()

    def connect(self, mirror, timeout=8, **kwargs):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=timeout)
        request = conn.request
        def send(method,url,headers):
            if mirror["tag"]=="archive":
                from urllib.parse import parse_qs, urlsplit
                fid = parse_qs(urlsplit(url).query)["id"][0]
                url = "/"+self.cloud_files[fid]
            return request(method,url,headers={**headers,"X-Test":mirror["tag"]})
        conn.request = send
        conn.connect()
        return conn

    def catalog(self, path, filename="", fresh=False):
        if path == INDEX:
            data = [dict(code="demo", name="小米 17（本地测试）", regions=[
                dict(name=name, page=p) for name, p in zip(("国行版", "国际版"), self.pages)])]
        elif path in self.pages:
            data = self.rows if path == self.pages[0] else self.rows[1:]
        else:
            urls = ["https://" + n + ".d.miui.com/V1/" + filename for n in ("bn", "cdnorg")]
            data = dict(urls=urls, md5='0'*32 if filename in self.bad else self.data[filename][1])
        return dict(data=data, time=int(time.time()))

    def show(self):
        self.w = Window(self.folder)
        self.w.bridge.seed = {}
        self.w.bridge.prefs.update(folder=str(self.folder), limit=6)
        self.w.bridge.store.get = self.catalog
        self.w.resize(1150, 790)
        self.w.show()
        self.wait("document.body.dataset.ready==='yes'")

    def shutdown(self):
        if self.w:
            self.w.close()
            for _ in range(400):
                pump()
                if not self.w.isVisible():
                    break
            self.assertFalse(self.w.isVisible())
            self.w = None
            pump(120)

    def js(self, code):
        out = []
        self.w.view.page().runJavaScript(code, out.append)
        for _ in range(300):
            pump(8)
            if out:
                return out[0]
        raise AssertionError(code)

    def wait(self, code, timeout=16):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.js("Boolean(" + code + ")"):
                return
            pump(45)
        raise AssertionError((code, self.js("document.body.innerText.slice(-700)")))

    def shot(self, name):
        if os.getenv("MIROM_TEST_SHOTS"):
            pump(900 if name.startswith("v4-") else 170)
            dest = Path(os.environ["MIROM_TEST_SHOTS"]) / (name+".png")
            self.assertTrue(self.w.view.grab().save(str(dest)))

    def click_individual(self, i):
        self.js(f"all('.get')[{i}].click()")
        self.wait("$('downloads').classList.contains('floating')")
        self.js("$('collapse').click()")

    def finish_five(self, count, start):
        self.wait("activeJobs().length===0", 25)
        elapsed = time.monotonic() - start
        self.assertEqual(len(self.w.bridge.history), 5)
        self.assertEqual(len({x["group"] for x in self.w.bridge.history}), count)
        self.assertTrue(self.js("all('.qItem').length==="+str(count)+" && past"))
        for item in self.w.bridge.history:
            filename = item["row"]["file"]
            self.assertEqual(item["result"].get("verification"), "passed", item)
            self.assertEqual((self.folder / filename).read_bytes(), self.data[filename][0])
            spans = sorted((a, b) for f, tag, a, b in self.requests
                           if f == filename and (a, b) != (0, 1))
            offset = 0
            for a, b in spans:
                self.assertEqual(a, offset)
                offset = b + 1
            self.assertEqual(offset, len(self.data[filename][0]))
        self.assertFalse(self.w.bridge.busy)
        self.assertIsNone(self.w.bridge.bandwidth)
        self.assertTrue(self.js("!$('limiter').disabled"))
        self.assertLess(40/elapsed, 6.15)
        print("5 files, %d rows, %.2f s, %.2f MB/s end-to-end, MD5 OK, no repeated payload" %
              (count, elapsed, 40/elapsed))

    def test_mixed(self):
        self.js("all('.pick')[0].click();$('region').selectedIndex=1;$('region').onchange()")
        self.wait("rows.length===4")
        self.js("all('.pick')[0].click();$('cartView').click()")
        self.assertTrue(self.js("$('cartDialog').open && cart.size===2"))
        self.js("all('[data-remove]')[1].click();$('cartClose').click();all('.pick')[0].click()")
        self.assertTrue(self.js("cart.size===2 && $('pickAll').indeterminate"))
        self.shot("picked")
        start = time.monotonic()
        self.js("$('batch').click()")
        self.wait("groups.size===1 && cart.size===0 && all('.qItem').length===1")
        self.js("showTab('library')")
        for i in range(1, 4):
            self.click_individual(i)
        self.js("showTab('downloads')")
        self.wait("all('.qItem').length===4 && activeJobs().length===5")
        self.assertEqual(len(self.w.bridge.running), 5)
        self.assertTrue(self.js("$('limiter').disabled && all('.qItem')[0].innerText.includes('2 个文件')"))
        self.js("send('start',{page,file:rows[1].file})")
        self.wait("$('toast').textContent.includes('已在下载')")
        self.js("$('toast').hidden=true")
        self.assertEqual(len(self.w.bridge.jobs), 5)
        self.wait("activeJobs().every(j=>j.progress?.done>0)")
        self.shot("mixed")
        self.finish_five(4, start)
        self.shutdown()
        self.show()
        self.js("showTab('downloads')")
        self.assertTrue(self.js("past&&all('.qItem').length===4"))
        self.shot("history")
        self.js("all('.qItem').find(b=>b.innerText.includes('批量下载')).click()")
        self.assertTrue(self.js("all('[data-job]').length===2 && $('outcome').textContent==='完整 MD5 一致'"))
        self.js("$('back').click();$('clearHistory').click();$('keepHistory').click()")
        self.assertTrue(self.js("groups.size===4"))
        self.js("$('clearHistory').click();$('eraseHistory').click()")
        self.wait("groups.size===0 && transfers.size===0")
        self.assertEqual(load_history(self.folder/"downloads.json"), [])
        self.assertTrue(all((self.folder/f).exists() for f in self.data))

    def test_five_clicks(self):
        start = time.monotonic()
        for i in range(5):
            self.click_individual(i)
        self.js("showTab('downloads')")
        self.wait("all('.qItem').length===5 && activeJobs().length===5")
        self.assertEqual(len(self.w.bridge.running), 5)
        self.finish_five(5, start)

    def test_one_batch(self):
        self.js("$('pickAll').click()")
        self.assertTrue(self.js("cart.size===5"))
        self.js("$('cartView').click()")
        self.shot("cart")
        start = time.monotonic()
        self.js("$('cartStart').click()")
        self.wait("all('.qItem').length===1 && activeJobs().length===5")
        self.assertEqual(len(self.w.bridge.running), 3)
        self.js("all('.qItem')[0].click()")
        self.wait("all('[data-job]').length===5 && task.stage==='download' && task.points.length>1")
        self.shot("batch")
        self.js("$('pause').click()")
        self.wait("task.paused")
        paused = self.js("task.row.file")
        self.assertTrue(self.js("activeJobs().filter(j=>j.stage==='queued').length===2"))
        self.js("all('[data-job]')[1].click()")
        self.wait("task.stage==='download' && task.progress.done>0")
        self.assertNotEqual(self.js("task.row.file"), paused)
        before = self.js("task.progress.done")
        self.wait("task.progress.done>"+str(before))
        self.js("all('[data-job]')[0].click();$('pause').click()")
        self.wait("!task.paused")
        self.js("$('back').click()")
        self.finish_five(1, start)

    def test_failure_and_queued_cancel(self):
        self.fail_files.add(self.rows[0]['file'])
        self.bad.add(self.rows[1]['file'])
        self.js("$('pickAll').click();$('batch').click()")
        self.wait("activeJobs().length>0")
        self.js("all('.qItem')[0].click();all('[data-job]')[4].click()")
        self.assertTrue(self.js("task.stage==='queued'"))
        self.js("$('pause').click()")
        self.wait("task.paused")
        self.js("$('cancel').click()")
        self.wait("task.done && task.result.cancelled")
        self.js("$('back').click()")
        self.wait("!activeJobs().length")
        self.assertFalse((self.folder/self.rows[4]["file"]).exists())
        self.assertTrue(self.js("groups.size===1 && [...transfers.values()].filter(j=>j.result.ok).length===2"))
        self.assertTrue(self.js("[...transfers.values()][1].result.verification==='failed'"))
        self.assertFalse(any(f==self.rows[4]["file"] for f, *_ in self.requests))
        self.fail_files.clear()
        self.js("all('.qItem')[0].click();all('[data-job]')[0].click();$('retry').click()")
        self.wait("task.done && task.result.ok")
        self.assertTrue(self.js("groups.size===2"))

    def test_group_controls_and_other_download(self):
        self.js("all('.pick').slice(0,4).forEach(c=>c.click());$('batch').click()")
        self.wait("groups.size===1")
        self.js("showTab('library')")
        self.click_individual(4)
        self.js("showTab('downloads');all('.qItem')[0].click()")
        self.wait("!$('batchPause').disabled&&task.stage==='download'")
        self.js("$('batchPause').click()")
        self.wait("groups.get(task.group).every(f=>f.paused)")
        self.assertTrue(self.js("activeJobs().some(f=>!f.paused && f.group!==task.group)"))
        self.js("$('batchPause').click()")
        self.wait("groups.get(task.group).every(f=>!f.paused)")
        self.js("$('batchCancel').click();$('keepBatch').click()")
        self.assertTrue(self.js("!$('confirmStop').open && activeJobs().length===5"))
        self.js("$('batchCancel').click();$('stopBatch').click()")
        self.wait("!activeJobs().length")
        self.assertTrue(self.js("groups.get(task.group).every(f=>f.result.cancelled)"))
        self.assertFalse(any(f==self.rows[3]["file"] for f, *_ in self.requests))
        single = self.rows[4]["file"]
        self.assertEqual((self.folder / single).read_bytes(), self.data[single][0])

    def test_preallocation_cancel_and_retry(self):
        entered = threading.Event()
        release = threading.Event()
        fill = M.write_prealloc

        def delayed(fh, size):
            entered.set()
            release.wait(5)
            return fill(fh, size)

        with patch.object(M, "write_prealloc", delayed):
            self.js("all('.get')[0].click()")
            self.wait("task?.stage==='probe'")
            for _ in range(100):
                if entered.is_set():
                    break
                pump(20)
            self.assertTrue(entered.is_set())
            self.js("$('cancel').click()")
            self.wait("task.stopping")
            release.set()
            self.wait("task.done&&task.result.cancelled")
        target = self.folder / self.rows[0]['file']
        self.assertTrue(Path(M.state_path(str(target))).exists())
        self.js("$('retry').click()")
        self.wait("task.done && task.result.ok")
        self.assertEqual(target.read_bytes(), self.data[target.name][0])

    def test_space_and_existing_file(self):
        # 模拟剩余空间只足够一个新包。已有同名文件必须保持原状。
        original = self.folder / self.rows[2]["file"]
        original.write_bytes(b"keep original")
        allocated = []

        def space(path, size):
            allowed = not allocated or not Path(allocated[0]).exists()
            allocated.append(path)
            return allowed, size*2 if allowed else 10

        with patch.object(M, 'check_space', space):
            self.js("all('.pick').slice(0,3).forEach(c=>c.click());$('batch').click()")
            self.wait("groups.size===1 && !activeJobs().length")
        self.assertEqual(original.read_bytes(), b"keep original")
        self.assertEqual(len(allocated), 2)
        self.assertEqual(Path(allocated[0]).read_bytes(), self.data[Path(allocated[0]).name][0])
        self.assertFalse(Path(allocated[1]).exists())
        self.assertTrue(any('空间不足' in x['result'].get('error','') for x in self.w.bridge.history))
        self.assertTrue(any(x['result'].get('mode')=='verify_only' for x in self.w.bridge.history))

    def test_small_batch_borrows_and_failover(self):
        self.delay = .36
        self.reject.add(self.rows[1]["file"])
        self.js("send('limit',{value:0})")
        self.wait("prefs.limit===0")
        self.js("$('pickAll').click();$('batch').click()")
        self.wait("activeJobs().length===5 && activeJobs().every(f=>f.stage!=='queued')")
        self.assertEqual(len(self.w.bridge.running), 5)
        self.assertTrue(self.js("all('.qItem').length===1"))
        self.wait("!activeJobs().length")
        self.assertTrue(all(r["result"]["ok"] for r in self.w.bridge.history))
        self.assertTrue(self.js("[...transfers.values()][1].winner==='bn' && "
                                "[...transfers.values()][1].events.some(v=>v.switched)"))
        self.assertTrue(self.js("[...transfers.values()][0].winner==='cdnorg'"))
        for f, (payload, _) in self.data.items():
            self.assertEqual((self.folder / f).read_bytes(), payload)

    def test_first_run_guide(self):
        self.wait("!$('brandGuide').hidden && prefs.brand_guide_seen")
        self.w.resize(900, 570)
        pump(120)
        self.assertTrue(self.js("""(()=>{
          const a=$('guideSwitch').querySelector('svg').getBoundingClientRect()
          const b=$('brandButton').getBoundingClientRect(), q=$('query').getBoundingClientRect()
          return a.left>=b.right && a.top>=b.top && a.bottom<=b.bottom && a.bottom<q.top &&
            $('closeGuide').getBoundingClientRect().right<q.right+15
        })()"""))
        self.js("$('guideSwitch').click()")
        self.wait("$('brandGuide').hidden && $('brandDialog').open && !$('modelHead').hidden")
        self.js("$('brandClose').click()")
        self.shutdown()
        self.show()
        self.assertTrue(self.js("$('brandGuide').hidden && prefs.brand_guide_seen"))
        self.assertTrue(self.js("maker==='xiaomi' && !$('modelHead').hidden"))

    def test_unified_favorites(self):
        # 从 Beta 1 的代号数组升级。混用共享机型和第三方品牌，切换及重启均不能漏掉。
        self.shutdown()
        pref = self.folder/"preferences.json"
        pref.write_text('{"favorites":["dizi","dizi","@huawei/harmony/HBN-AL00"]}', encoding="utf8")
        def reopen():
            self.w = Window(self.folder, snapshot=True)
            self.w.resize(1150, 790)
            self.w.show()
            self.wait("document.body.dataset.ready==='yes' && rows.length")
        reopen()
        self.js("all('.pick')[0].click();$('fav').click()")
        self.wait("prefs.favorites.includes('pudding')")
        self.js("all('.rowStar')[1].click()")
        self.wait("prefs.favorites.length===4 && $('fav').classList.contains('filled')")
        self.assertTrue(self.js("current.code==='pudding' && all('.rowStar.filled').length>=2"))
        self.js("$('query').value='no_match';$('query').oninput();$('stars').click()")
        self.wait("favorites && all('.model').length===4 && !$('query').value")
        self.assertTrue(self.js("all('.rowStar').every(b=>b.classList.contains('filled'))"))
        self.js("all('.model')[1].click()")
        self.wait("maker==='huawei' && current?.code==='@huawei/harmony/HBN-AL00' && rows.length")
        self.assertTrue(self.js("favorites && all('.model').length===4 && cart.size===1"))
        self.shot("favorites")
        self.js("$('query').value='红米';$('query').oninput()")
        self.wait("all('.model').length===1 && all('.model')[0].dataset.code==='dizi'")
        self.js("$('query').value='';$('query').oninput()")
        self.js("all('.model')[0].click()")
        self.wait("maker==='redmi' && current?.code==='dizi' && favorites")
        self.js("switchBrand('poco')")
        self.wait("maker==='poco' && models.length && favorites")
        self.assertTrue(self.js("all('.model').length===4 && all('.model').filter(b=>b.dataset.code==='dizi').length===1"))
        self.js("$('query').value='pudding';$('query').oninput();all('.model')[0].click()")
        self.wait("maker==='xiaomi' && current?.code==='pudding' && all('.model').length===1 && rows.length")
        self.assertTrue(self.js("cart.size===1 && favorites && $('fav').getAttribute('aria-pressed')==='true'"))
        self.js("$('query').value='';$('query').oninput();all('.rowStar')[1].click()")
        self.wait("prefs.favorites.length===3 && !prefs.favorites.includes('@huawei/harmony/HBN-AL00')")
        self.assertTrue(self.js("current.code==='pudding' && $('fav').classList.contains('filled')"))
        self.shutdown()
        reopen()
        self.js("$('stars').click()")
        self.wait("favorites && all('.model').length===3 && prefs.favorites.includes('dizi')")
        self.js("$('fav').click()")
        self.wait("all('.model').length===2 && !prefs.favorites.includes('pudding') && prefs.favorites.includes('dizi')")

    def test_brand_switch_and_shared_cart(self):
        # 用随程序分发的目录快照点击十个入口，不向外站发请求。
        self.shutdown()
        self.w = Window(self.folder, snapshot=True)
        self.w.resize(1200, 780)
        self.w.show()
        self.wait("document.body.dataset.ready==='yes' && rows.length")
        self.assertTrue(self.js("!document.querySelector('#brandCue,#brandFoot,.brandTip,#brandButton i,#brandButton[title],#brandList i')"))
        self.assertTrue(self.js("getComputedStyle($('brandButton'),'::before').pointerEvents==='none'"))
        self.assertTrue(self.js("$('region').selectedOptions[0].textContent.includes('🇨🇳')"))
        self.assertEqual(self.js("regionText('印度尼西亚版 (印尼版) (ID)')"),"🇮🇩  印度尼西亚")
        self.assertEqual(self.js("regionText('印度版 (IN)')"),"🇮🇳  印度")
        self.assertTrue(self.js("regionText('C185').includes('地区代码')"))
        self.shot("v4-home")
        self.js("all('.pick')[0].click();$('brandButton').click()")
        self.wait("$('brandDialog').open && all('[data-maker]').length===10")
        self.assertTrue(self.js("maker==='xiaomi' && $('brandButton').classList.contains('visited') && $('brandButton').innerText.trim()==='小米'"))
        self.assertTrue(self.js("all('#brandList button').every((n,i,a)=>n.querySelector('svg,img') && (!i || n.offsetTop>a[i-1].offsetTop))"))
        self.assertEqual(self.js("all('#brandList b').map(n=>n.textContent).join('/')"),
                         "小米/REDMI/POCO/一加/OPPO/realme/vivo/iQOO/HUAWEI/HONOR")
        self.assertEqual(self.js("getComputedStyle(document.querySelector('[data-maker=oneplus] b')).fontWeight"),"900")
        self.js("document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowDown',bubbles:true}))")
        self.assertEqual(self.js("document.activeElement.dataset.maker"),"redmi")
        self.js("$('brandList').querySelector('[aria-pressed=true]').focus()")
        centered = """(()=>{
          const mid=n=>{const r=n.getBoundingClientRect();return r.left+r.width/2}
          return [...all('#brandList button'),$('brandButton')].every(btn=>{
            const range=document.createRange()
            range.selectNodeContents(btn.querySelector('b'))
            return Math.abs(mid(range)-mid(btn))<=0.5
          })
        })()"""
        self.assertTrue(self.js(centered))
        hit = """btn=>{
           const icon=btn.querySelector('.brandIcon').getBoundingClientRect(), label=btn.querySelector('b').getBoundingClientRect()
           const a=[icon.left+icon.width/2,icon.top+icon.height/2],b=[label.left+label.width/2,label.top+label.height/2]
           return [a,b,[(a[0]+b[0])/2,(a[1]+b[1])/2]].every(p=>document.elementFromPoint(...p)===btn)
        }"""
        self.assertTrue(self.js("all('#brandList button').every("+hit+")"))
        self.assertEqual(self.js("all('#brandList svg[data-pose]').length"),9)
        self.assertEqual(self.js("Array.from(new Set(Object.values(poses))).sort().join('/')"),
                         "left/lower-left/lower-right/right/top-left/top-right")
        original_faces = self.js("all('#brandList .brandIcon').map(n=>n.innerHTML).join('')")
        self.shot("v4-picker")
        for brand in ("redmi","poco","oneplus","oppo","realme","vivo","iqoo","huawei","honor","xiaomi"):
            self.js(f"""if(!$('brandDialog').open)$('brandButton').click();
                document.querySelector('[data-maker={brand}]').click()""")
            self.wait(f"maker==='{brand}' && models.length && !$('brandDialog').open")
            self.assertTrue(self.js("models.every(belongs)"))
            self.assertTrue(self.js("("+hit+")($('brandButton'))"))
            self.assertTrue(self.js("!document.querySelector('#brandButton i,#brandList i')"))
            self.assertTrue(self.js("Math.abs($('brandButton').querySelector('b').getBoundingClientRect().x + $('brandButton').querySelector('b').getBoundingClientRect().width/2 - document.querySelector('nav').clientWidth/2)<=0.5"))
            self.assertTrue(self.js('''(()=>{
              const btn=$('brandButton'), face=$('brandList').querySelector('[aria-pressed=true]')
              return ['.brandIcon','b'].every(q=>btn.querySelector(q).outerHTML===face.querySelector(q).outerHTML)
                && btn.scrollWidth<=btn.clientWidth
            })()'''))
            self.assertTrue(self.js("$('brandList').querySelector('[aria-pressed=true]').dataset.maker===maker"))
            self.assertTrue(self.js("cart.size>=1"))
            if brand in ("redmi","poco"):
                continue
            self.wait("rows.length>0")
            if brand in ("oneplus","oppo","realme","vivo"):
                if brand != "vivo":
                    self.assertTrue(self.js("!document.querySelector('[data-kind=direct]').hidden"))
                    self.js("document.querySelector('[data-kind=direct]').click()")
                self.wait("routes.get(expanded)?.routes?.length>0")
                self.js("document.querySelector('.expanded .pick').click()")
                self.shot("v4-"+brand)
            elif brand != "xiaomi":
                self.wait("routes.get(expanded)?.routes?.length>0")
                self.assertTrue(self.js("all('.get.outside').every(n=>n.closest('article').querySelector('.pick').disabled)"))
                if brand in ("huawei","honor"):
                    self.assertTrue(self.js("rows.some(r=>r.kind==='component'&&r.sha256)&&!rows.some(r=>r.drive)"))
                    self.shot("v4-direct-"+brand)
                    archive = "huawei-pura-80-hed-lx9" if brand=="huawei" else "honor-90-5g-rea-nx9"
                    self.js(f"choose(models.find(m=>m.regions.some(r=>r.page.endsWith('/{archive}'))))")
                    self.wait("rows.some(r=>r.drive)&&routes.get(expanded)?.routes?.length>0")
                    self.js("document.querySelector('.expanded .get').click()")
                    self.wait("$('confirmArchive').open")
                    self.js("$('backArchive').click()")
                    self.assertEqual(self.js("transfers.size"),0)
                if brand=="iqoo":
                    self.assertTrue(self.js("rows.some(r=>r.kind==='recovery'&&r.sha256)&&rows.some(r=>r.kind==='ota')"))
                    self.assertTrue(self.js("current.regions.length>=3"))
                self.shot("v4-"+brand)
        self.assertEqual(self.js("all('#brandList .brandIcon').map(n=>n.innerHTML).join('')"), original_faces)
        self.js("$('cartView').click()")
        self.wait("$('cartDialog').open && cart.size===5")
        self.shot("v4-cart")
        self.w.resize(900,570)
        self.js("$('cartClose').click();$('brandButton').click()")
        pump(140)
        self.assertTrue(self.js("$('brandDialog').getBoundingClientRect().right<=innerWidth && $('brandDialog').scrollHeight<innerHeight"))
        self.assertTrue(self.js(centered))
        self.shot("v4-min")

    def test_huawei_and_xiaomi_separate(self):
        """网盘较慢时，两个单击任务的进度、实测长度和线路仍应独立。"""
        self.slow_cloud = True
        fid, name = "h"*22, "Huawei_1.0.0.29.zip"
        self.cloud_files = {fid: name}
        payload = b"PK"+b"a"*(12*M.MB-2)
        self.data = {**self.data, name:(payload, hashlib.md5(payload).hexdigest())}
        page = "@huawei/archive/huawei-y9"
        def catalog(key, filename="", fresh=False):
            if key == "@huawei":
                data = [dict(name="华为 Y9", code="huawei:y9", display="第三方存档",
                             regions=[dict(name="按型号查看", page=page)])]
            elif key == page:
                data = (dict(urls=[feeds.drive_url(fid)], drive=fid) if filename else
                        [dict(file=name, page=page, brand="huawei", version="1.0.0.29",
                              region="未标地区", android="", kind="archive", drive=fid,
                              channel="存档", date="—", size="2 GB")])
            else:
                return self.catalog(key, filename, fresh)
            return dict(data=data, time=int(time.time()))

        self.w.bridge.store.get = catalog
        self.js("switchBrand('huawei')")
        self.wait("rows[0]?.drive")
        started = time.monotonic()
        with patch.object(feeds, "resolve_public", side_effect=lambda url, name: url):
            self.click_individual(0)
            self.js("switchBrand('xiaomi')")
            self.wait("rows.length && !rows[0].drive")
            self.click_individual(0)
            self.js("showTab('downloads')")
            self.wait("groups.size===2 && all('.qItem').length===2 && activeJobs().every(j=>j.progress?.done>0 && j.winner)")
            self.assertTrue(self.js("activeJobs().every(j=>j.progress.total===j.size && summary([j]).done===j.progress.done)"))
            self.assertTrue(self.js("$('sumSpeed').textContent.includes(rate(activeJobs().reduce((n,j)=>n+speedOf(j),0)))"))
            self.assertTrue(self.js("activeJobs().every(j=>{const b=all('.qItem').find(x=>x.dataset.group===j.group);return b.innerText.includes(bytes(j.size)) && b.innerText.includes(lineTitle(j.winner))})"))
            self.assertNotIn("按型号查看",self.js("$('jobList').innerText"))
            self.assertNotIn("2 GB",self.js("$('jobList').innerText"))
            self.shot("mixed-archive")
            self.wait("activeJobs().length===1 && activeJobs()[0].row.drive")
            self.wait("!activeJobs().length && past")
        elapsed = time.monotonic() - started
        self.assertGreaterEqual(elapsed, 20 / 6 - .1)
        self.assertEqual((self.folder/name).read_bytes(), payload)
        xiaomi = self.rows[0]["file"]
        self.assertEqual((self.folder/xiaomi).read_bytes(), self.data[xiaomi][0])
        self.assertIn("12.0 MB", self.js("$('jobList').innerText"))
        self.assertNotIn("2 GB", self.js("$('jobList').innerText"))
        self.assertEqual(len({j["group"] for j in load_history(self.folder/"downloads.json")}), 2)

    def test_public_cloud_and_direct_batch(self):
        self.data = dict(self.data)
        self.cloud_files = {"f"*22:"Cloud_A.zip","g"*22:"Cloud_B.zip"}
        base = self.catalog
        cloud_rows = []
        for fid,filename in self.cloud_files.items():
            payload = b"PK"+fid.encode()*(M.MB//6)
            self.data[filename] = payload,hashlib.md5(payload).hexdigest()
            cloud_rows.append(dict(file=filename,page="@honor/archive/honor-test",brand="honor",
                                   version="8.0",android="",kind="archive",drive=fid,channel="存档",date="—",size="4 MB"))

        def catalog(path, filename="", fresh=False):
            if path=="@honor":
                data = [dict(name="荣耀", code="honor:test", display="第三方存档",
                             regions=[dict(name="存档",page=cloud_rows[0]["page"])])]
            elif path==cloud_rows[0]["page"]:
                if filename:
                    fid = next(k for k,v in self.cloud_files.items() if v==filename)
                    data = dict(urls=[feeds.drive_url(fid)],drive=fid)
                else:
                    data = cloud_rows
            else:
                return base(path,filename,fresh)
            return dict(data=data,time=int(time.time()))

        self.w.bridge.store.get = catalog
        self.js("switchBrand('honor')")
        self.wait("rows.length===2 && rows[0].drive")
        self.js("$('pickAll').click();switchBrand('xiaomi')")
        self.wait("rows.length && !rows[0].drive && cart.size===2")
        with patch.object(feeds,"resolve_public",side_effect=lambda url,name:url) as check:
            self.js("all('.pick')[0].click();$('batch').click()")
            self.wait("transfers.size===3 && groups.size===1")
            self.assertFalse(self.js("$('confirmArchive').open"))
            self.assertEqual(check.call_count,2)
            self.wait("!activeJobs().length",timeout=18)
        self.assertTrue(self.js("[...transfers.values()].every(t=>t.result.ok)"))
        for file in self.cloud_files.values():
            self.assertEqual((self.folder/file).read_bytes(),self.data[file][0])
        payloads=[f for f,tag,start,end in self.requests if tag=="archive" and end>1]
        self.assertEqual(list(dict.fromkeys(payloads)),list(self.cloud_files.values()))
        self.assertEqual(payloads,sorted(payloads))
        self.assertNotIn("confirm=", (self.folder/"downloads.json").read_text(encoding="utf8"))

    def test_cross_vendor_transfer(self):
        base = self.catalog
        mapping = {"oneplus":"一加 13","oppo":"OPPO Find X8","realme":"真我 Realme 10",
                   "vivo":"vivo X100","iqoo":"iQOO 13","honor":"荣耀 100 Pro","huawei":"华为 Pura 70 Pro"}
        self.data = dict(self.data)
        vendor_files = {}
        for i, key in enumerate(mapping):
            filename = ("PD2309F-update-full_1707035085.zip" if key=="vivo" else key+"-ota-example.zip")
            filename = {"iqoo":"PD2408F-update-full.zip","honor":"update_full_base.zip",
                        "huawei":"update_full_preload.zip"}.get(key,filename)
            payload = b"PK"+bytes([65+i])*(M.MB*4+31)
            self.data[filename] = payload,hashlib.md5(payload).hexdigest()
            vendor_files[key] = filename

        def catalog(path, filename="", fresh=False):
            if not path.startswith("@"):
                return base(path,filename,fresh)
            key = path.split("/")[0][1:]
            if "/" not in path:
                data = [dict(name=mapping[key], code=key+":model", display="测试",
                             regions=[dict(name="测试地区",page=path+"/model")])]
            elif filename:
                hosts = (["in-sysup-txdl.vivoglobal.com"] if key in ("vivo","iqoo") else
                         ["gauss-otacostmanual-cn.allawnfs.com","componentota-manual-cn.allawnfs.com"])
                data = dict(urls=["https://"+h+"/ota/"+filename for h in hosts],
                            md5=self.data[filename][1] if key in ("oneplus","oppo","realme") else None)
                if key=="honor":
                    data["urls"]=["https://update.hihonorcdn.com/TDS/data/bl/files/v1/f1/full/"+filename]
                if key=="huawei":
                    data["urls"]=["https://update.dbankcdn.com/download/data/pub_13/HWHOTA_hota_900_9/test/v3/abc/full/"+filename]
                if not data["md5"]:
                    data.update(exact=len(self.data[filename][0]),sha256=hashlib.sha256(self.data[filename][0]).hexdigest())
            else:
                data = [dict(file=vendor_files[key],page=path+"/v1",brand=key,
                             version="15.0.2",android="",channel="测试",kind="recovery",date="—",size="4 MB")]
            return dict(data=data,time=int(time.time()))

        self.w.bridge.store.get = catalog
        self.js("all('.pick')[0].click()")
        for key in mapping:
            self.js(f"switchBrand('{key}')")
            self.wait(f"maker==='{key}' && rows[0]?.brand==='{key}' && routes.has(rows[0].file)")
            self.js("all('.pick')[0].click()")
        self.wait("cart.size===8")
        self.js("$('batch').click()")
        self.wait("transfers.size===8 && groups.size===1")
        self.js("switchBrand('xiaomi')")
        self.wait("!activeJobs().length",timeout=24)
        self.assertTrue(self.js("[...transfers.values()].every(j=>j.result.ok)"),
                        self.js("JSON.stringify([...transfers.values()].map(j=>j.result))"))
        self.assertEqual(self.js("cart.size"),0)
        for name in [self.rows[0]["file"],*vendor_files.values()]:
            self.assertEqual(hashlib.md5((self.folder/name).read_bytes()).hexdigest(),self.data[name][1])
            spans=sorted((start,end) for f,_,start,end in self.requests if f==name and end>1)
            total=0
            for start,end in spans:
                self.assertEqual(start,total)
                total=end+1
            self.assertEqual(total,len(self.data[name][0]))
        self.assertEqual(len({j["group"] for j in load_history(self.folder/"downloads.json")}),1)

    def test_close_batch(self):
        self.js("$('pickAll').click();$('batch').click()")
        self.wait("activeJobs().some(j=>j.stage==='download' && j.progress?.done>0)")
        self.shutdown()
        history = load_history(self.folder/"downloads.json")
        self.assertEqual(len(history), 5)
        self.assertEqual(len({r["group"] for r in history}), 1)
        self.assertTrue(all(r["result"]["cancelled"] for r in history))
        self.assertFalse(list(self.folder.glob('*.lock')))
        self.show()
        self.js("showTab('downloads');all('.qItem')[0].click()")
        self.assertTrue(self.js("task.result.cancelled&&all('[data-job]').length===5"))
        self.js("$('retry').click()")
        self.wait("task.done && task.result.ok")
        self.assertEqual((self.folder/self.rows[0]["file"]).read_bytes(), self.data[self.rows[0]["file"]][0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
