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
        conn.request = lambda method, url, headers: request(method, url, headers={
            **headers, "X-Test": mirror["tag"]})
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
            pump(170)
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
