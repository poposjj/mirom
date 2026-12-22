"""用回环 HTTP 响应逐段核对流量、内容、限速和连接调节，不请求公网固件。"""
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mirom as M
from transfers import TransferPool
from adaptive import AdaptivePlan, Connections, compatible

MB = M.MB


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
        case = self.server.case
        tag = self.headers["X-Test"]
        start, end = map(int, self.headers["Range"].split("=")[1].split("-"))
        length = end - start + 1
        assert 0 <= start <= end < len(case.data)
        is_info = end == 1 and start == 0
        # 限速采样后的第一个未对齐区间。模拟正式传输的短暂故障和持续慢速响应。
        if start % MB and case.transfer_case and not case.transfer_started:
            case.transfer_started = True
            if case.transfer_case == "temporary":
                self.send_response(503)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(case.data)}")
            self.send_header("Content-Length", str(length))
            self.send_header("ETag", '"original"')
            self.end_headers()
            case.events.append((start, end, tag))
            for _ in range(10):
                self.wfile.write(case.data[start:start+1024])
                start += 1024
                time.sleep(.41)
            self.wfile.write(case.data[start:end+1])
            return
        if not is_info and length == MB and case.sample_case:
            with case.sample_lock:
                lane = len(case.sample_offsets)
                case.sample_offsets.append(start)
            if case.sample_case == "early-fail" and lane == 1:
                time.sleep(.12)
            if ((case.sample_case in ("mixed", "bad-etag") and lane == 1)
                    or (case.sample_case == "early-fail" and lane == 0)):
                if lane == 1:
                    time.sleep(.12)
                if case.sample_case == "bad-etag":
                    self.send_response(206)
                    self.send_header("ETag", '"different"')
                else:
                    self.send_response(503)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if case.sample_case == "slow" and lane < 2:
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(case.data)}")
                self.send_header("Content-Length", str(length))
                self.send_header("ETag", '"original"')
                self.end_headers()
                time.sleep(.16)
                self.wfile.write(case.data[start:start+4096])
                time.sleep(.2)
                self.close_connection = True
                return
        fail = case.reject and tag == "cdnorg" and not is_info and length > MB // 2
        if fail:
            case.rejected.append((tag, start, end))
            self.send_response(503)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if not is_info and tag == "bn":
            time.sleep(.15)
        if case.ramp and length > MB:
            time.sleep(.72)
        if case.degrade and tag == "cdnorg" and length > MB:
            time.sleep(.40)
        if case.tail_flow and tag == "cdnorg" and length > MB and start < 24*MB:
            time.sleep(.40)
        quiet = case.silent and tag == "cdnorg" and length > MB
        self.send_response(206)
        if quiet:
            self.send_header("Connection", "close")
        self.send_header("Content-Range", f"bytes {start}-{end}/{len(case.data)}")
        chunked = case.chunked and length > MB
        if chunked:
            self.send_header("Transfer-Encoding", "chunked")
        else:
            self.send_header("Content-Length", str(length))
        self.send_header("ETag", '"new"' if tag == case.changed and not is_info else '"original"')
        self.end_headers()
        if chunked:
            case.events.append((start, end, tag))
            self.wfile.write(f"{length:x}\r\n".encode() + case.data[start:end+1] + b"\r\n0\r\n\r\n")
            return
        if quiet:
            case.blocked.append((start, time.monotonic()))
            self.connection.settimeout(9)
            self.connection.recv(1)
            return
        if case.tail_flow and tag == "cdnorg" and start >= 24*MB:
            for pos in range(start, end + 1, MB//8):
                last = min(pos + MB//8, end + 1)
                time.sleep(.15)
                self.wfile.write(case.data[pos:last])
                case.events.append((pos, last - 1, tag))
            return
        if case.degrade and tag == "cdnorg" and start >= 44*MB and length > MB:
            # 发出半个单元后让四条连接同时停住，验证新线路从真实写入位置接手。
            stop = start + MB//2
            self.wfile.write(case.data[start:stop])
            case.events.append((start, stop-1, tag))
            case.blocked.append((stop, time.monotonic()))
            self.connection.settimeout(9)
            self.connection.recv(1)
            self.close_connection = True
            return
        case.events.append((start, end, tag))
        self.wfile.write(case.data[start:end+1])


class AdaptiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.case = self
        threading.Thread(target=self.http.serve_forever, args=(.05,), daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.reject = self.ramp = self.degrade = self.chunked = False
        self.silent = self.tail_flow = False
        self.blocked = []
        self.changed = None
        self.events, self.rejected = [], []
        self.stages, self.measures, self.points, self.errors = [], [], [], []
        self.job = None
        self.sample_case = None
        self.transfer_case = None
        self.transfer_started = False
        self.sample_offsets = []
        self.sample_lock = threading.Lock()
        for name, target in (("http_connect", self.connection), ("detect_disk", lambda _: ("ssd", "ssd"))):
            p = patch.object(M, name, target)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.close_job)

    def close_job(self):
        if self.job and self.job.is_alive():
            self.job.cancel()
            self.job.join(12)

    def connection(self, mirror, timeout=8, **kwargs):
        conn = http.client.HTTPConnection(*self.http.server_address, timeout=timeout)
        request = conn.request
        conn.request = lambda method, url, headers: request(method, url, headers={
            **headers, "X-Test": mirror["tag"]})
        conn.connect()
        return conn

    def setup_file(self, size):
        blocks = [bytes([i % 251]) * min(MB, size - i * MB) for i in range((size+MB-1)//MB)]
        self.data = b"".join(blocks)
        self.hash = hashlib.md5(self.data).hexdigest()
        self.filename = "demo-ota_full-OS4.0.1.0-17.0-" + self.hash[:10] + ".zip"
        self.path = self.root / self.filename

    def start(self, limit=0, names=("bn", "cdnorg"), cap=32, pool=None):
        urls = ["https://" + name + ".d.miui.com/OS4.0.1.0/" + self.filename for name in names]
        self.job = M.MiromEngine(urls[0], outdir=str(self.root), limit_mbps=limit,
                                 max_conns=cap, catalog_urls=urls, protect_existing=True,
                                 single=True, transfer_pool=pool, extra_args=dict(md5=self.hash, no_prealloc=True, chunk_mb=2))
        self.job.on_stage = lambda key, *_: self.stages.append(key)
        self.job.on_log = lambda msg: None
        self.job.on_error = self.errors.append
        self.job.on_progress = self.points.append
        self.job.on_measure = self.measures.append
        self.job.start()

    def finish(self, timeout=22):
        self.job.join(timeout)
        self.assertFalse(self.job.is_alive())
        self.assertFalse(self.errors, self.errors)
        self.assertTrue(self.job.result["ok"], self.job.result)
        self.assertEqual(self.job.result["verification"], "passed")
        self.assertEqual(self.path.read_bytes(), self.data)
        self.assertFalse(Path(M.state_path(str(self.path))).exists())

    def verify_ranges(self, offset=0):
        intervals = sorted((a, b) for a, b, _ in self.events if (a, b) != (0, 1))
        for a, b in intervals:
            self.assertEqual(a, offset, intervals)
            offset = b + 1
        self.assertEqual(offset, len(self.data))
        self.assertEqual(self.points[-1]["done"], len(self.data))

    def wait(self, check, duration=7):
        end = time.monotonic()+duration
        while not check():
            if time.monotonic() > end:
                self.fail(str((self.stages, self.errors)))
            time.sleep(.02)

    def test_reuse(self):
        self.setup_file(16*MB+117)
        self.start()
        self.finish()
        self.verify_ranges()
        self.assertEqual(self.job.result["sample_bytes"], 4*MB)
        self.assertEqual(self.points[-1]["retries"], 0)
        self.assertEqual(self.job.result["selected"], "cdnorg")
        self.assertEqual(sum(b-a+1 for a, b, _ in self.events), len(self.data)+4)
        self.assertEqual([r["lanes"] for r in self.measures[-1]["probe"]], [2, 2])
        print("payload", len(self.data), "received", len(self.data)+4, "reused", 4*MB)

    def test_chunked_range_reuse(self):
        self.chunked = True
        self.setup_file(12*MB+117)
        self.start(cap=1)
        self.finish()
        self.verify_ranges()
        self.assertEqual(self.points[-1]["retries"], 0)

    def test_one_valid_sample_survives_sibling_failure(self):
        self.setup_file(12*MB+33)
        self.sample_case = "mixed"
        self.start(names=("cdnorg",))
        self.finish()
        self.verify_ranges()
        row = self.measures[-1]["probe"][0]
        self.assertTrue(row["ok"])
        self.assertEqual(row["lanes"], 1)
        self.assertEqual(self.job.result["sample_bytes"], MB)
        self.assertEqual(row["sample_failures"], 1)

    def test_slow_prefix_continues_at_first_unwritten_byte(self):
        self.setup_file(12*MB+33)
        self.sample_case = "slow"
        with patch.object(AdaptivePlan, "SAMPLE_WINDOW", .1):
            self.start(names=("cdnorg",))
            self.finish()
        self.assertEqual(len(self.sample_offsets[:2]), 2)
        got = self.job.result["sample_bytes"]
        self.assertGreater(got, 0)
        self.assertLessEqual(got, 8192)
        for start in self.sample_offsets[:2]:
            self.assertTrue(any(start < a <= start+4096 for a, b, _ in self.events))
        self.assertEqual(got+sum(b-a+1 for a,b,_ in self.events if (a,b)!=(0,1)),len(self.data))

    def test_failed_first_sample_allows_second_response(self):
        self.setup_file(12*MB+33)
        self.sample_case = "early-fail"
        self.start(names=("cdnorg",))
        self.finish()
        self.verify_ranges()
        row = self.measures[-1]["probe"][0]
        self.assertTrue(row["ok"])
        self.assertFalse(row.get("err"))
        self.assertEqual(row["sample_failures"], 1)

    def test_conflicting_identity_still_blocks_sampled_route(self):
        self.setup_file(12*MB+33)
        self.sample_case = "bad-etag"
        self.start(names=("cdnorg",))
        self.job.join(8)
        self.assertFalse(self.job.is_alive())
        self.assertFalse(self.job.result["ok"])
        self.assertIn("标识", self.measures[-1]["probe"][0]["err"])

    def test_limited_trickle_does_not_trigger_stall(self):
        self.setup_file(2*MB+1167)
        self.transfer_case = "trickle"
        self.start(2, pool=TransferPool(2))
        self.finish()
        self.assertTrue(self.transfer_started)
        self.assertFalse(any(m["chosen"] and m["chosen"]["reason"] == "stall" for m in self.measures))
        self.verify_ranges()

    def test_single_route_recovers_from_temporary_503(self):
        self.setup_file(2*MB+1167)
        self.transfer_case = "temporary"
        self.start(2, names=("cdnorg",), pool=TransferPool(2))
        self.finish()
        self.assertTrue(self.transfer_started)
        self.assertEqual(self.points[-1]["retries"], 1)
        self.verify_ranges()

    def test_limits(self):
        for limit, size in ((.01, 23003), (.25, 675117), (2, 9*MB+13)):
            with self.subTest(limit=limit):
                self.events.clear()
                self.points.clear()
                self.setup_file(size)
                self.start(limit)
                self.finish()
                self.verify_ranges()
                avg = self.points[-1]["avg"]
                print("cap",limit,"average",round(avg,4),"MiB/s","elapsed",round(self.points[-1]["elapsed"],3))
                self.assertLessEqual(avg, limit*1.03)
                self.assertGreater(avg, limit*.76)
                self.assertTrue(all(p["done"] <= (p["elapsed"]+.05)*limit*MB for p in self.points))


    def test_pause_resume(self):
        self.setup_file(6*MB+71)
        self.start(2)
        self.wait(lambda: self.points and self.points[-1]["done"] > MB)
        self.assertTrue(self.job.pause())
        time.sleep(.6)
        mark = self.points[-1]["done"]
        time.sleep(.75)
        self.assertEqual(self.points[-1]["done"], mark)
        self.assertTrue(self.job.resume())
        self.finish()
        self.verify_ranges()
        self.assertLessEqual(max(p["avg"] for p in self.points), 2.08)

    def test_cancel_during_sampling(self):
        self.setup_file(6*MB+23)
        self.start(.25)
        self.wait(lambda: "sample" in self.stages)
        self.job.cancel()
        self.job.join(3)
        self.assertFalse(self.job.is_alive())
        self.assertTrue(self.job.result["cancelled"])
        self.assertTrue(Path(M.state_path(str(self.path))).exists())

    def test_checkpoint(self):
        self.setup_file(8*MB+25)
        self.path.write_bytes(self.data[:3*MB] + bytes(len(self.data)-3*MB))
        Path(M.state_path(str(self.path))).write_text(json.dumps(dict(
            size=len(self.data), unit=M.UNIT, bitmap="01"*3+"00"*6)), encoding="utf-8")
        self.start(2)
        self.finish()
        self.verify_ranges(offset=3*MB)
        self.assertLessEqual(self.points[-1]["avg"], 2.05)

    def test_failover_limited(self):
        self.setup_file(7*MB+17)
        self.reject = True
        self.start(2, pool=TransferPool(2))
        self.finish()
        self.verify_ranges()
        self.assertTrue(self.rejected)
        self.assertEqual(self.job.result["selected"], "bn")
        self.assertLessEqual(self.points[-1]["avg"], 2.05)

    def test_changed_resource(self):
        self.setup_file(12*MB+21)
        self.changed = "cdnorg"
        self.start()
        self.finish()
        self.assertEqual(self.job.result["selected"], "bn")
        rows = self.measures[-1]["probe"]
        self.assertIn("标识", next(r["err"] for r in rows if r["tag"] == "cdnorg"))

    def test_only_compatible(self):
        def item(name, prefix, validator):
            return (dict(tag=name, path="/v/file.zip?q="+name),
                    dict(size=100, prefix=prefix, ttfb_ms=1, connect_ms=1, validator=validator))
        alive = [item("a", b"PK", None), item("b", b"PK", None), item("c", b"xx", None)]
        self.assertEqual(len(compatible(alive, None, {t:{} for t in "abc"})), 1)
        self.assertEqual(len(compatible(alive, "1234567890",
                                        {t:{} for t in "abc"})), 2)

    def test_controller(self):
        c = Connections(32)
        self.assertEqual(c.target, 8)
        for t, (speed, target) in enumerate(((8,8), (8,16), (16,16), (16,16),
                                             (16,24), (27,24), (27,24), (27,32),
                                             (28,32), (28,24)), 1):
            self.assertEqual(c.observe(speed, 100, now=t), target)
        self.assertEqual(c.observe(12, 100, now=11, errors=1), 16)
        self.assertEqual(Connections(1).observe(10, 100, now=1), 1)
        c = Connections(12)
        for t in range(10):
            self.assertEqual(c.observe(2, 100, now=t, limit=2), 8)

    def test_repeated_trials_back_off(self):
        c = Connections(32)
        trials = []
        for t in range(110):
            rate = min(63, c.target*2.7)
            c.observe(rate, 400, now=t)
            if c.reason == "trial" and c.target == 32:
                trials.append(t)
        self.assertEqual(len(trials), 3)
        self.assertGreaterEqual(trials[2] - trials[1], 45)
        self.assertEqual(c.target, 24)
        self.assertGreater(c.deferred[32][1], 200)
        print("32-connection trials (s)", trials, "next", c.deferred[32][1])

    def test_switch_discards_previous_observations(self):
        alive = [(dict(tag=tag, path="/device/fw.zip"),
                  dict(size=8*MB, prefix=b"PK", connect_ms=0, ttfb_ms=n))
                 for n, tag in enumerate(("cdnorg", "bn"))]
        data = dict(probe=[dict(tag=m["tag"]) for m, _ in alive])
        plan = AdaptivePlan(alive, "1234567890", data, lambda: None, {})
        plan.controller = Connections(32)
        plan.controller.deferred[16] = (3, 360)
        plan.controller.ready_at = 360
        dl = SimpleNamespace(nconn=8, paused_at=None, pause_time=0, retries=0, limiter=None,
                             stop=threading.Event(), t0=0, q=range(1000), ctr=SimpleNamespace(n=0),
                             interrupt_stale_requests=lambda: None, start_workers=lambda: None)
        for t, rate in enumerate([26, 28, 4, 3], 1):
            plan.update(dl, rate, t)
        self.assertEqual(data["chosen"]["reason"], "slow")
        self.assertEqual(plan.primary["tag"], "bn")
        self.assertFalse(plan.controller.deferred)
        self.assertEqual(plan.peak, 0)
        self.assertEqual(dl.nconn, 8)
        plan.update(dl, 17, 5)
        plan.update(dl, 18, 6)
        self.assertEqual(dl.nconn, 16)

    def test_no_spike_switch(self):
        c = Connections(32)
        c.observe(12, 200, now=1)
        c.observe(13, 200, now=2)
        c.observe(1, 200, now=3, falling=True)
        self.assertEqual(c.target, 16)
        self.assertIsNone(c.baseline)

    def test_live_request_accounting(self):
        d = M.Downloader([dict(tag="bn")], "/v/f", str(self.root/"f"), 2*MB)
        idle = object()
        engaged = object()
        d._register(idle)
        d._register(engaged)
        d.request_started(engaged, d.mirrors[0])
        self.assertEqual(d.active_connections(), 1)
        d.paused.set()
        self.assertEqual(d.active_connections(), 0)
        d.paused.clear()
        d._unregister(engaged)
        self.assertEqual(d.active_connections(), 0)

    def test_stalled_range_handoff(self):
        self.degrade = True
        self.setup_file(60*MB+113)
        self.start(cap=4, pool=TransferPool(0))
        self.wait(lambda: len(self.blocked) == 4, 7)
        self.wait(lambda: any(p["chosen"] and p["chosen"]["reason"]=="stall" for p in self.measures), 6)
        delay = time.monotonic()-self.blocked[-1][1]
        self.finish(12)
        self.assertLess(delay, 4.5)
        self.verify_ranges()
        self.assertEqual(self.job.result["selected"], "bn")
        for pos, _ in self.blocked:
            self.assertIn(pos, [a for a, b, tag in self.events if tag=="bn"])
        self.assertEqual(self.points[-1]["retries"], 0)
        print("stalled HTTP source switched after", round(delay, 2), "seconds, no duplicate payload")

    def test_slow_tail_with_continuous_delivery(self):
        self.tail_flow = True
        self.setup_file(28*MB)
        self.start(cap=2, pool=TransferPool(0))
        self.finish(16)
        self.verify_ranges()
        decisions = [p["chosen"] for p in self.measures if p["chosen"]]
        self.assertEqual({d["tag"] for d in decisions}, {"cdnorg"})
        self.assertGreater(self.points[-1]["elapsed"], 4)
        self.assertTrue(all(p["peak"] <= self.points[-1]["peak"] for p in self.points))
        print("continuous tail finished on original route, no duplicate bytes")

    def test_zero_baseline_and_detached_socket(self):
        self.silent = True
        self.setup_file(12*MB)
        self.start(cap=2, pool=TransferPool(0))
        self.wait(lambda: len(self.blocked) == 2)
        self.wait(lambda: any(p["chosen"] and p["chosen"]["reason"] == "stall" for p in self.measures))
        elapsed = time.monotonic() - self.blocked[0][1]
        self.finish(9)
        self.assertLess(elapsed, 4.5)
        self.assertLess(self.points[-1]["elapsed"], 6)
        self.assertEqual(self.job.result["selected"], "bn")
        self.assertEqual(self.points[-1]["retries"], 0)
        self.verify_ranges()
        print("silent body / Connection: close, handoff %.2fs" % elapsed)

    def test_switch_back_after_budget_change(self):
        alive = [(dict(tag=tag, path="/d/f.zip"), dict(size=200*MB, prefix=b"PK", connect_ms=0, ttfb_ms=n))
                 for n, tag in enumerate(("cdnorg", "bn", "aliyun"))]
        data = dict(probe=[dict(tag=m["tag"]) for m, _ in alive])
        plan = AdaptivePlan(alive, "1234567890", data, lambda: None, {})
        plan.remaining_at_start = 200*MB
        plan.controller = Connections(32)
        dl = M.Downloader([alive[0][0]]*8, "/d/f.zip", str(self.root/"f"), 200*MB)
        dl.adaptive = plan
        dl.start_workers = lambda: None
        with patch.object(M.time, "monotonic") as clock:
            clock.return_value = 0
            for t, rate in enumerate([38, 40, 0, 0], 1):
                plan.update(dl, rate*MB, t)
            self.assertEqual(plan.primary["tag"], "bn")
            plan.pool = SimpleNamespace(budget=lambda _: (6, 6))
            clock.return_value = 2
            plan.poll(dl)
            self.assertEqual(dl.nconn, 6)
            clock.return_value = 3.2
            plan.poll(dl)
            self.assertEqual(plan.primary["tag"], "cdnorg")
            self.assertEqual(data["chosen"]["reason"], "stall")
            self.assertEqual(dl.nconn, 6)
            clock.return_value = 6.4
            plan.poll(dl)
            self.assertEqual(plan.primary["tag"], "aliyun")
            clock.return_value = 12
            plan.poll(dl)
            self.assertEqual(plan.primary["tag"], "aliyun")

    def test_paused_and_tail_backlog_empty(self):
        alive = [(dict(tag=tag, path="/d/f.zip"), dict(size=8000*MB, prefix=b"PK", connect_ms=0, ttfb_ms=n))
                 for n, tag in enumerate(("cdnorg", "bn"))]
        data = dict(probe=[dict(tag=m["tag"]) for m, _ in alive])
        plan = AdaptivePlan(alive, "1234567890", data, lambda: None, {})
        plan.remaining_at_start = 8000*MB
        plan.controller = Connections(32)
        dl = M.Downloader([alive[0][0]]*8, "/d/f.zip", str(self.root/"f"), 8000*MB)
        dl.q.clear()
        dl.adaptive = plan
        with patch.object(M.time, "monotonic") as clock:
            clock.return_value = 10
            plan._reset_clock(dl)
            plan.peak = 60*MB
            for t in range(11, 15):
                clock.return_value = dl.last_write = t
                dl.ctr.add(2*MB)
                plan.poll(dl)
            self.assertEqual(plan.primary["tag"], "cdnorg")
            dl.pause()
            clock.return_value = 40
            plan.poll(dl)
            dl.resume()
            clock.return_value = 41
            plan.poll(dl)
            self.assertEqual(plan.primary["tag"], "cdnorg")
            clock.return_value = 44.1
            plan.poll(dl)
            self.assertEqual(plan.primary["tag"], "bn")

    def test_rolling_peak_and_timing(self):
        meter = M.TransferMeter()
        done = 0
        for i, speed in enumerate([16, 16, 16, 16, 16, 16, 259, 16, 16, 16, 16, 16], 1):
            done += speed*MB//2
            meter.sample(i/2, done)
        self.assertAlmostEqual(meter.peak/MB, 56.5)
        self.assertAlmostEqual(meter.sample(6.5, done+8*MB)/MB, 16)
        self.assertAlmostEqual(meter.sample(9.5, done+8*MB), 0)
        self.assertAlmostEqual(meter.peak/MB, 56.5)
        short = M.TransferMeter()
        short.sample(.5, 4*MB)
        self.assertEqual(short.peak, 0)
        short.sample(1.5, 6*MB, finished=True)
        self.assertEqual(short.peak, 4*MB)
        jitter = M.TransferMeter()
        for t in [.6, 1.1, 1.65, 2.2, 2.75, 3.3, 4.05]:
            self.assertAlmostEqual(jitter.sample(t, t*10*MB)/MB, 10)
        self.assertAlmostEqual(jitter.peak/MB, 10)
        print("259 MB/s half-second burst -> 56.50 MB/s over 3s; sustained output unchanged")

    def test_real_ramp(self):
        self.ramp = True
        self.setup_file(118*MB+97)
        self.start(cap=16)
        self.finish()
        self.verify_ranges()
        seen = {p["conns"] for p in self.points}
        self.assertTrue({8, 16}.issubset(seen), seen)
        self.assertLessEqual(max(seen), 16)
        print("target connections", sorted(seen))


if __name__ == "__main__":
    unittest.main(verbosity=2)
