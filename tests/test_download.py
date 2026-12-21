"""下载流程回归测试，使用临时文件和本地模拟响应，禁止联网。"""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mirom as M

REAL_PROBE = M.probe
REAL_SPEED_TEST = M.speed_test
REAL_AUTOTUNE = M.autotune


class LocalConnection:
    """模拟支持分段读取的镜像。"""
    def __init__(self, case):
        self.case = case
        self.sock = None

    def request(self, method, path, headers):
        spec = headers["Range"].split("=")[1]
        self.start, self.end = map(int, spec.split("-"))
        self.case.requests.append(spec)

    def getresponse(self):
        data = self.case.payload
        span = data[self.start:self.end+1]
        headers = {"Content-Range": f"bytes {self.start}-{self.end}/{len(data)}",
                   "Content-Length": str(len(span))}
        stream = io.BytesIO(span)
        return types.SimpleNamespace(status=206, read=stream.read, read1=stream.read1, getheader=headers.get)

    def close(self):
        pass


class DownloadTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        self.folder = Path(use(tempfile.TemporaryDirectory()))
        self.good = self.payload = b"A" * (2 * M.UNIT)
        digest = hashlib.md5(self.good).hexdigest()[:10]
        self.file = self.folder / f"rom_{digest}.zip"
        self.url = "https://cdnorg.d.miui.com/V1/" + self.file.name
        self.state = Path(M.state_path(str(self.file)))
        self.requests = []
        self.cache = self.folder / "cache.json"
        score = dict(MBps=1.0, cv=2.0, nconn=1, errors=0)
        probe = dict(ok=True, size=len(self.good), ttfb_ms=1, server="local", range=True)
        use(contextlib.redirect_stdout(io.StringIO()))
        use(patch.dict(os.environ, {k: "" for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "MIROM_PREALLOC")}))
        use(patch("socket.create_connection", side_effect=AssertionError("禁止联网")))
        use(patch("socket.gethostbyname", side_effect=AssertionError("禁止联网")))
        use(patch.dict(M.HOOKS, {k: None for k in M.HOOKS}))
        use(patch.multiple(M, TUNE_CACHE=str(self.cache), CURRENT_LOCK=None, PROXY=None, CTX=M.CTX,
                           detect_disk=Mock(return_value=("ssd", "SSD")), probe=Mock(return_value=probe),
                           speed_test=Mock(return_value=score), autotune=Mock(return_value=(score, [score])),
                           http_connect=lambda *a, **kw: LocalConnection(self)))
        self.allocations = []
        original = M.start_prealloc

        def start(*a):
            thread = original(*a)
            self.allocations.append(thread)
            return thread
        use(patch.object(M, "start_prealloc", start))
        stack.callback(lambda: [t.join() for t in self.allocations])

    def flow(self, *opts):
        args = M.build_parser().parse_args([self.url, "-o", str(self.folder), "--no-lock", *opts])
        return M.run_flow(args)

    def checkpoint(self, bits):
        self.state.write_text(json.dumps(dict(size=len(bits)*M.UNIT, unit=M.UNIT,
                                              bitmap=bytes(bits).hex())), encoding="utf-8")

    def test_00_control(self):
        """对照组。正常下载应通过校验并清理断点。"""
        self.assertEqual(self.flow(), 0)
        self.assertTrue(self.file.read_bytes() == self.good)
        self.assertFalse(self.state.exists())

    def test_01_skip(self):
        """选择跳过时，校验不通过也应保留原文件。"""
        original = b"B" * len(self.good)
        self.file.write_bytes(original)
        self.assertEqual(self.flow("--verify-only"), 2)
        M.probe.assert_not_called()
        self.assertTrue(self.file.read_bytes() == original, f"文件被改写，分片请求 {self.requests}")
        self.assertEqual(self.requests, [])

    def test_02_missing_data(self):
        """只剩断点时，重建的数据文件必须从头下载。"""
        self.checkpoint([1, 0])
        rc = self.flow("--no-verify")
        data = self.file.read_bytes()
        self.assertFalse(rc == 0 and data != self.good,
                         f"返回 {rc}，请求 {self.requests}，首字节 {data[:1]!r}")

    def test_03_retry(self):
        """校验失败后重试应重新读取数据。"""
        self.payload = b"B" * len(self.good)
        self.assertEqual(self.flow(), 2)
        self.payload = self.good
        self.requests.clear()
        results = []
        for flags in [(), ("--force",)]:
            self.requests.clear()
            results.append((self.flow(*flags), bool(self.requests)))
        self.assertEqual(results, [(0, True), (0, True)], "每次都应成功且发出新的分片请求")

    def test_04_manual(self):
        """手动指定连接数应能正常完成。"""
        self.assertEqual(self.flow("--conns", "4"), 0)

    def test_05_limit(self):
        """0.25 MB/s 下应在约 2 秒内放行 512 KiB。"""
        now = [0.0]
        def advance(dt):
            now[0] += dt
            self.assertLessEqual(now[0], 5, "模拟时间超过 5 秒仍未放行")
        clock = types.SimpleNamespace(monotonic=lambda: now[0], sleep=advance)
        with patch.object(M, "time", clock):
            M.RateLimiter(0.25*M.MB).consume(M.READ)
        self.assertAlmostEqual(now[0], 2, delta=0.1)

    def test_06_probe_label(self):
        """仅测速没有做文件校验，不应显示已校验。"""
        engine = M.MiromEngine(self.url, outdir=str(self.folder), probe=True)
        engine.run()
        self.assertTrue(engine.result["ok"])
        self.assertEqual(engine.result["mode"], "probe")
        self.assertEqual(engine.result["verification"], "skipped")
        self.assertFalse(self.file.exists())
        self.assertFalse(self.cache.exists())

    def test_07_fragmented(self):
        """交错断点只应重新请求缺少的单元。"""
        self.file.write_bytes(b"A" * (4*M.UNIT))
        self.checkpoint([0, 1, 0, 1])
        dl = M.Downloader([{}], "/V1/test", str(self.file), 4*M.UNIT)
        dl.load_state()
        self.assertEqual(sum(e-s+1 for s, e in dl.q), 2*M.UNIT)
        self.assertEqual(sorted(dl.q), [(0, M.UNIT-1), (2*M.UNIT, 3*M.UNIT-1)])

    def test_08_no_prealloc(self):
        """关闭预分配时不应再次调用预分配函数。"""
        with patch.object(M, "write_prealloc", wraps=M.write_prealloc) as alloc:
            self.assertEqual(self.flow("--no-prealloc"), 0)
            self.assertEqual(alloc.call_count, 0)

    def test_09_multi(self):
        """两条优质线路应共享 8 个连接的预算。"""
        score = dict(MBps=5, cv=1, nconn=8)
        M.autotune.return_value = score, [score]
        with patch.object(M.Downloader, "run", autospec=True, return_value=False) as run:
            self.flow("--max-conns", "8", "--multi")
            self.assertLessEqual(run.call_args.args[0].nconn, 8)

    def test_10_cancel(self):
        """调优开始前取消应正常返回，不应抛异常。"""
        M.HOOKS["cancelled"] = lambda: M.speed_test.call_count == len(M.expand_mirrors(M.parse_url(self.url)))
        self.assertEqual(self.flow(), 130)

    def test_11_cache_age(self):
        """复用调优记录不应刷新原始测量时间。"""
        host = M.CDN_HOSTS[0][1]
        ts = time.time() - 23*3600
        M.save_tune({host: dict(ts=ts, conns=2, MBps=1, cv=1)})
        self.assertEqual(self.flow("--probe"), 0)
        self.assertEqual(M.load_tune()[host]["ts"], ts)

    def test_12_proxy(self):
        """清空显式代理且没有环境代理时，下一次任务应直连。"""
        self.assertEqual(self.flow("--probe", "--proxy", "http://proxy.invalid:8080"), 0)
        self.assertEqual(self.flow("--probe"), 0)
        self.assertIsNone(M.PROXY)

    def test_13_lock(self):
        """后续测速任务不应清理其他任务持有的同名锁。"""
        first = M.MiromEngine(self.url, outdir=str(self.folder))
        first.run()
        self.assertTrue(first.result["ok"])
        lock = Path(str(self.file) + ".lock")
        self.assertFalse(lock.exists())
        lock.write_text("12345", encoding="ascii")  # 模拟另一个任务已在同一路径建锁
        second = M.MiromEngine(self.url, outdir=str(self.folder), probe=True)
        second.run()
        self.assertTrue(second.result["ok"])
        self.assertTrue(lock.exists(), "测速任务删除了先前下载路径上的新锁")

    def test_14_space(self):
        """空间预检失败时不应已经开始预分配。"""
        with patch("shutil.disk_usage", return_value=types.SimpleNamespace(free=1024)):
            self.assertEqual(self.flow(), 1)
        for thread in self.allocations:
            thread.join()
        self.assertFalse(self.file.exists(), "空间预检失败后仍留下了文件")

    def test_15_probe_read(self):
        """探测时若镜像忽略分段请求并返回 200，不应无上限读取响应体。"""
        conn = Mock()
        resp = conn.getresponse.return_value
        resp.status = 200
        resp.read.return_value = b""
        mirror = M.expand_mirrors(M.parse_url(self.url))[0]
        with patch("socket.gethostbyname", return_value="127.0.0.1"), patch("socket.create_connection"), \
                patch.object(M, "http_connect", return_value=conn):
            result = REAL_PROBE(mirror)
        self.assertFalse(result["ok"])
        self.assertNotIn(unittest.mock.call(), resp.read.call_args_list, "执行了不带长度限制的 read()")


    def test_hyperos(self):
        for name, expected in (
            ("duchamp-ota_full-OS4.0.1.0.XNLCNXM-user-17.0-615c5c10a4.zip", "615c5c10a4"),
            ("dijun-ota_incremental-OS3.0.303.0.WODCNXM-OS3.0.304.0.WODCNXM-user-16.0-e6cde567dc.zip", "e6cde567dc"),
            ("dijun-images-OS3.0.304.0.WODCNXM-user-20260921.0000.00-16.0-cn-8f9d5e3a8c.tgz", "8f9d5e3a8c"),
        ):
            self.assertEqual(M.embedded_hash(name), expected)

    def test_signed_link(self):
        info = M.parse_url(self.url + "?id=5#download")
        mirrors = M.expand_mirrors(info, ["extra.invalid"], True)
        self.assertEqual([m["host"] for m in mirrors], [info["host"]])
        self.assertTrue(mirrors[0]["path"].endswith(".zip?id=5"))
        with self.assertRaises(ValueError):
            M.parse_url("https://xiaomirom.com/download/phone/")

    def test_full_md5(self):
        digest = hashlib.md5(self.good).hexdigest()
        self.assertEqual(self.flow("--md5", digest.upper(), "--no-verify"), 0)
        wrong = digest[:10] + ("1" if digest[10] == "0" else "0") + digest[11:]
        self.assertEqual(self.flow("--verify-only", "--md5", wrong), 2)
        self.assertTrue(self.file.read_bytes() == self.good)
        self.assertEqual(self.flow("--md5", "invalid"), 2)

    def test_copy_preserves_original(self):
        self.file.write_bytes(b"before")
        self.assertEqual(self.flow("--save-as", "second.zip"), 0)
        self.assertEqual(self.file.read_bytes(), b"before")
        self.assertTrue((self.folder / "second.zip").read_bytes() == self.good)
        self.payload = b"X" * len(self.good)
        self.assertEqual(self.flow("--save-as", "third.zip"), 2)

    def test_incorrect_ranges(self):
        for cr in ["bytes 1-2/100", "bytes 0-1/200", "bytes 0-1/*", None]:
            r = Mock(status=206)
            r.getheader.side_effect = {"Content-Range": cr}.get
            with self.assertRaises(M.RangeError):
                M._validate_range(r, 0, 1, 100)

    def test_inconsistent_sizes(self):
        good = M.probe.return_value
        M.probe.side_effect = lambda m: dict(good, size=len(self.good) + int(m["tag"] != "cdnorg"))
        self.assertEqual(self.flow("--multi"), 0)
        self.assertEqual(M.speed_test.call_count, 1)

    def test_partial_tail(self):
        dl = M.Downloader([{}], "/V1/test", str(self.file), 2*M.UNIT+42)
        dl._mark(2*M.UNIT, 2*M.UNIT+41)
        self.assertEqual(dl.bm_bytes(), 42)

    def test_disallow_bad_checkpoint(self):
        self.file.write_bytes(b"B"*len(self.good))
        self.checkpoint([2, 0])
        self.assertEqual(self.flow("--no-verify"), 0)
        self.assertTrue(self.file.read_bytes() == self.good)

    def test_sampling_budget(self):
        mirror = M.expand_mirrors(M.parse_url(self.url))[0]
        mirror["size"] = len(self.payload)
        score = REAL_SPEED_TEST(mirror, 4, len(self.payload), byte_limit=65536)
        self.assertEqual(score["bytes"], 65536)
        self.assertGreater(score["MBps"], 0)
        self.assertEqual(len(self.requests), 4)
        self.assertEqual(sum(int(b) - int(a) + 1 for a, b in
                             (v.split("-") for v in self.requests)), 65536)

    def test_ramp_budget(self):
        M.speed_test.side_effect = lambda m, n, size, **kw: dict(
            bytes=kw["byte_limit"], MBps=n, cv=1, errors=0)
        _, rows = REAL_AUTOTUNE({}, 512*M.MB, [4, 8, 16, 32], 100, 13*M.MB)
        self.assertEqual([row["bytes"] for row in rows], [8*M.MB, 5*M.MB])

    def test_small_package(self):
        M.probe.return_value["stall_rate"] = M.MB
        self.assertEqual(self.flow(), 0)
        M.autotune.assert_not_called()
        M.speed_test.assert_not_called()

    def test_resume_average(self):
        self.checkpoint([1, 0])
        self.file.write_bytes(self.good)
        samples = []
        M.HOOKS["progress"] = samples.append
        self.assertEqual(self.flow(), 0)
        for d in samples:
            self.assertAlmostEqual(d["avg"] * d["elapsed"] * M.MB, d["done"]-M.UNIT)

    def test_network_options_are_local(self):
        observed = []
        def probe(m):
            task = M._local.task
            observed.append((task.proxy, task.context.check_hostname))
            return dict(M.probe.return_value)
        M.probe.side_effect = probe
        self.assertEqual(self.flow("--probe", "--proxy", "proxy.invalid:8080", "--insecure"), 0)
        self.assertEqual(observed[-1], (("proxy.invalid", 8080), False))
        self.assertEqual(self.flow("--probe"), 0)
        self.assertEqual(observed[-1], (None, True))

    def test_persist_failed(self):
        with patch("os.replace", side_effect=OSError("no space")):
            dl = M.Downloader([{}], "/V1/test", str(self.file), M.UNIT)
            self.assertFalse(dl.save_state())
            self.assertIn("no space", dl.state_error)


if __name__ == "__main__":
    unittest.main(verbosity=2)
