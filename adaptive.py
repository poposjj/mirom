"""白熊下载器桌面版。用未完成的文件区间比较线路，正式传输期间用有效吞吐调节并发。"""
from collections import Counter, defaultdict
import queue
import threading
import time

import mirom as M


def compatible(alive, expected, rows):
    """仅在有校验依据且文件标识一致时跨线路取数据。无法确认时只用一条。"""
    def key(pair):
        m, r = pair
        return (m["path"].split("?", 1)[0], r["size"], r["prefix"])

    groups = Counter(map(key, alive))
    ordered = sorted(alive, key=lambda pair: (pair[1]["ttfb_ms"] + pair[1]["connect_ms"], pair[0]["tag"]))
    first = max(ordered, key=lambda pair: groups[key(pair)])
    same = [pair for pair in ordered if key(pair) == key(first)]
    # 同一文件在不同 CDN 上可能有不同的 ETag。缺少预期校验值时要求相同的强 ETag。
    if not expected:
        # 同一文件有多份副本时，优先选择相互印证最多的一组。
        # 单个低延迟但无标识的节点不能让其它可交叉验证的线路全部失效。
        counts = Counter(r.get("validator") for _,r in same if r.get("validator"))
        first = max(same, key=lambda pair: counts.get(pair[1].get("validator"),1))
        validator = first[1].get("validator")
        same = [p for p in same if p[1].get("validator")==validator] if validator else [first]
    for m, r in alive:
        if (m, r) not in same:
            rows[m["tag"]].update(ok=False, err="无法确认是同一份固件")
        m["validator"] = r.get("validator")
    return [m for m, _ in same]


class Connections:
    """按线路记录试升收益，使用单调时钟控制再次尝试的间隔。"""
    def __init__(self, ceiling, initial=8):
        self.ceiling = max(1, min(32, ceiling))
        self.steps = sorted({min(self.ceiling, n) for n in (1, 2, 4, 8, 16, 24, 32)})
        self.index = self.steps.index(min(self.ceiling, initial))
        self.deferred = {}
        self.reason = ""
        self.ready_at = 0
        self.clear_window()

    def clear_window(self):
        self.baseline = None
        self.readings = []

    @property
    def target(self):
        return self.steps[self.index]

    def _backoff(self, now, reason):
        level = self.target
        count = self.deferred.get(level, (0, 0))[0] + 1
        # 首次退回只等待几秒。重复无收益时，按档位延长间隔。
        delay = (3 if reason == "errors" else 6, 45, 150, 300)[min(count-1, 3)]
        self.deferred[level] = (count, now + delay)
        self.index = max(0, self.index - 1)
        self.ready_at = now + 3
        self.reason = reason
        self.clear_window()

    def observe(self, speed, available, *, now, errors=0, limit=0, falling=False):
        self.reason = ""
        if errors:
            self._backoff(now, "errors")
        elif limit and speed >= limit * .92:
            self.clear_window()
            self.ready_at = now + 3
        elif falling or speed <= 0:
            # 链路突降交给换线策略，避免一边减连接一边测新线路。
            self.clear_window()
        else:
            self.readings.append(speed)
            self.readings = self.readings[-2:]
            if len(self.readings) < 2:
                return self.target
            avg = sum(self.readings) / 2
            if self.baseline is not None:
                if avg < self.baseline * 1.08:
                    self._backoff(now, "rollback")
                else:
                    self.deferred.pop(self.target, None)
                    self.baseline = None
                    self.ready_at = now + 1
            elif self.index + 1 < len(self.steps):
                nxt = self.steps[self.index+1]
                retry_at = self.deferred.get(nxt, (0, 0))[1]
                if now >= max(self.ready_at, retry_at) and available >= nxt:
                    self.index += 1
                    self.baseline = avg
                    self.readings.clear()
                    self.reason = "trial"
        return self.target


class AdaptivePlan:
    # A time budget for measuring, not a minimum throughput requirement.
    SAMPLE_WINDOW = 2.5

    def __init__(self, alive, expected, measure, publish, result):
        self.measure, self.publish, self.result = measure, publish, result
        self.rows = {v["tag"]: v for v in measure["probe"]}
        self.sources = compatible(alive, expected, self.rows)
        self.lock = threading.Lock()
        self.primary = self.sources[0]
        self.vendor = self.primary.get("brand")
        self.initial = (2 if len(self.sources) == 1 else 4) if self.vendor else 8
        self.version = 0
        self.reported = 0
        self.reused = 0
        self.last_errors = 0
        self.last_pause = 0
        self.peak = self.previous = 0
        self.slow_windows = 0
        self.pending_reason = "initial"
        self.sequence = 0
        self.trial_history = {}
        self.tried = set()
        self.stalled = set()
        self.fallback = None
        self.remaining_at_start = None
        self.pool = None
        self.sharing = 1

    def _jobs(self, dl):
        # 队列此时只含已经核对过断点、按 UNIT 对齐的未下载区间。
        free = dl.nunit - dl.done_n
        if free<=0:
            return []
        copies = 2 if not dl.limiter and free >= len(self.sources) * 4 and len(self.sources) * 2 <= min(10, dl.max_conns) else 1
        if self.vendor:
            # 单源和多 CDN 均从每源一个可复用的分片起步。
            copies = 1
        count = min(free, len(self.sources) * copies)
        sample = M.UNIT
        if dl.limiter:
            # 低限速下缩小样本。分片剩余部分以原始偏移交还下载队列。
            sample = min(sample, max(1024, int(dl.limiter.rate / self.sharing * min(.2, 1 / count))))
        jobs = []
        for i in range(count):
            start, end = dl.q.popleft()
            last = min(end, start + M.UNIT - 1)
            if last < end:
                dl.q.appendleft((last + 1, end))
            jobs.append((self.sources[i % len(self.sources)], start, last, min(last, start + sample - 1)))
        return jobs

    @staticmethod
    def _fetch(dl, job):
        mirror, start, _, end = job
        # 样本先申请总额度再请求。计时排除本地限速等待，避免比较的是排队顺序。
        if not dl.allow(end - start + 1):
            raise InterruptedError("已停止")
        begin = time.monotonic()
        conn = M.http_connect(mirror, timeout=7)
        dl._register(conn)
        dl.request_started(conn, mirror)
        try:
            if dl.stop.is_set():
                raise InterruptedError("已停止")
            conn.request("GET", mirror["path"], headers=M._headers(mirror, (start, end)))
            resp = conn.getresponse()
            M._validate_range(resp, start, end, dl.size, mirror.get("validator"), brand=mirror.get("brand"))
            data = bytearray()
            while len(data) < end - start + 1:
                if dl.stop.is_set():
                    raise InterruptedError("已停止")
                # After verifying the range, keep any contiguous prefix from a slow source.
                # A connection without a first byte is still bounded by the socket timeout.
                if data and time.monotonic() - begin >= AdaptivePlan.SAMPLE_WINDOW:
                    break
                try:
                    block = resp.read1(min(65536, end - start + 1 - len(data)))
                except TimeoutError:
                    if data:
                        break
                    raise
                if not block:
                    raise M.RangeError("分片不完整")
                data.extend(block)
            return data, begin, time.monotonic()
        finally:
            dl._unregister(conn)
            conn.close()

    def _sample(self, dl, jobs, resume):
        # 只在主线程更新位图、测速表及进度。每个网络线程最多缓冲一个单元。
        todo, ready = queue.Queue(), queue.Queue()
        for job in jobs:
            todo.put(job)

        def fetch():
            while not dl.stop.is_set():
                try:
                    job = todo.get_nowait()
                except queue.Empty:
                    return
                try:
                    ready.put((job, self._fetch(dl, job), None))
                except Exception as exc:
                    # A second connection may time out even on a working route. A conflicting
                    # ETag/range/body format still disqualifies the route in either arrival order.
                    reason = (str(exc) or type(exc).__name__)[:120]
                    invalid = (isinstance(exc, M.RangeError) and not reason.startswith("HTTP ")
                               and reason != "分片不完整")
                    if isinstance(exc, TimeoutError):
                        reason = "连接或读取超时"
                    ready.put((job, None, (reason, invalid)))

        samples = defaultdict(list)
        invalid_routes = set()
        outstanding = Counter(m["tag"] for m, *_ in jobs)
        count = min(len(jobs), dl.max_conns, 10)
        if dl.limiter:
            count = min(count, max(1, int(dl.limiter.rate / M.MB * 2 / self.sharing)))
        pool = [M._thread(fetch) for _ in range(count)]
        for t in pool:
            t.start()
        try:
            with open(dl.out, "r+b", buffering=0) as fh:
                pending = len(jobs)
                while pending and not dl.stop.is_set():
                    sp = dl.tick()
                    if sp is not None:
                        dl.report_progress(sp, 0, resume)
                    if dl.paused.is_set():
                        dl.stop.wait(.05)
                        continue
                    try:
                        (m, start, last, end), response, error = ready.get(timeout=.1)
                    except queue.Empty:
                        continue
                    pending -= 1
                    row = self.rows[m["tag"]]
                    parts = samples[m["tag"]]
                    outstanding[m["tag"]] -= 1
                    if error:
                        dl.q.appendleft((start, last))
                        reason, invalid = error
                        row["sample_failures"] = row.get("sample_failures", 0) + 1
                        if invalid:
                            invalid_routes.add(m["tag"])
                        if invalid or (not parts and not outstanding[m["tag"]] and m["tag"] not in invalid_routes):
                            row.update(ok=False, err=reason)
                        M.log("分片测速失败，区间已交还队列 %s %s" % (m["tag"], reason))
                    else:
                        data, begin, finish = response
                        fh.seek(start)
                        if fh.write(data) != len(data):
                            raise OSError("测速分片写入不完整")
                        next_byte = start + len(data)
                        if next_byte == last + 1:
                            dl._mark(start, last)
                        else:
                            # Partial units are never in the resume bitmap until the suffix lands.
                            dl.q.appendleft((next_byte, last))
                            if next_byte <= end:
                                row["partial_sample"] = True
                                M.log("慢线路 %s 已保留 %s，从字节 %d 继续" %
                                      (m["tag"], M.human(len(data)), next_byte))
                        dl.ctr.add(len(data))
                        dl.written += len(data)
                        dl.last_write = time.monotonic()
                        dl.per[m["tag"]] = dl.per.get(m["tag"], 0) + len(data)
                        self.reused += len(data)
                        if m["tag"] not in invalid_routes:
                            row["ok"] = True
                            row.pop("err", None)
                        parts.append((len(data), begin, finish))
                        span = max(p[2] for p in parts) - min(p[1] for p in parts)
                        total = sum(p[0] for p in parts)
                        row.update(stall_kbps=round(total / max(.001, span) / 1024, 2),
                                   sampled=total, lanes=len(parts))
                    self.result["sample_bytes"] = self.reused
                    self.publish()
        finally:
            if dl.stop.is_set():
                dl._kick_conns()
            for t in pool:
                t.join()

    def begin(self, dl, resume):
        self.remaining_at_start = dl.size - resume
        self.cap = min(dl.max_conns, max(1, self.remaining_at_start // (4 * M.MB)))
        if self.vendor:
            self.cap = min(self.cap, 2 if self.primary["tag"]=="archive" else 8 if len(self.sources) == 1 else 16)
            M.log("厂商线路 %d 条可复用，初始最多 %d 连接，上限 %d" %
                  (len(self.sources), self.initial, self.cap))
        if dl.limiter:
            self.cap = min(self.cap, max(1, int(dl.limiter.rate / M.MB * 2)))
        if self.pool:
            share = self.pool.join(dl, self.cap, self.disk_cap)
            if share.rate:
                dl.limiter = share
            dl.max_conns, self.sharing = self.pool.budget(dl)
        jobs = self._jobs(dl)
        M.stage("sample", "边下边测速", 2)
        self._sample(dl, jobs, resume)
        if dl.stop.is_set():
            return False
        ranked = [m for m in self.sources if self.rows[m["tag"]]["ok"]]
        ranked.sort(key=lambda m: self.rows[m["tag"]].get("stall_kbps") or 0, reverse=True)
        if not ranked:
            reasons = [self.rows[m["tag"]].get("err") for m in self.sources]
            self.result["error"] = (reasons[0] if len(reasons)==1 and reasons[0]
                                    else "未找到可继续下载的线路，请查看下方分片测速和任务日志")
            return False
        self.sources, self.primary = ranked, ranked[0]
        cap = self.cap
        if self.pool:
            cap, self.sharing = self.pool.budget(dl)
        self.controller = Connections(cap, self.initial)
        self.trial_history[self.primary["tag"]] = self.controller.deferred
        dl.nconn = dl.nconn0 = self.controller.target
        dl.mirrors = [self.primary] * dl.nconn
        self.selected(dl, "initial")
        self._reset_clock(dl)
        M.log("测速分片已写入 %s，后续下载跳过这些字节" % M.human(self.reused))
        M.stage("download", "正在下载", 3)
        return True

    def _reset_clock(self, dl, *, reset_stall=True):
        self.last_poll = time.monotonic()
        # 变更连接预算时只重建速度基准，不能反复推迟已有的无进度超时。
        if reset_stall:
            self.watch_from = self.last_poll
        self.last_size = dl.ctr.n
        self.last_errors = dl.retries
        self.last_pause = dl.pause_time
        self.peak = self.previous = self.slow_windows = 0

    def selected(self, dl, reason):
        with self.lock:
            # 通知发出前可能又有网络线程报告线路故障，优先处理最新的切换。
            if self.reported != self.version:
                return
            tag = self.primary["tag"]
            self.sequence += 1
            elapsed = max(0, (dl.paused_at or time.monotonic()) - dl.t0 - dl.pause_time)
            self.measure["chosen"] = dict(tag=tag, conns=dl.nconn, reused=self.reused,
                                           reason=reason, seq=self.sequence, elapsed=elapsed)
        self.publish()
        self.result.update(selected=tag, target=dl.nconn)
        cause = {"stall": "持续 3 秒无数据，切换线路", "budget": "重新分配多任务连接", "initial": "分片测速完成", "slow": "持续低速，切换线路", "failure": "请求失败，切换线路",
                 "trial": "尝试增加连接", "rollback": "增速不足 8%，回退", "errors": "发生重试，减少连接"}
        M.log("%s | 当前线路 %s，目标 %d 个连接" % (cause[reason], tag, dl.nconn))

    def unavailable(self, failed, error):
        """网络线程只报告线路变化，计时、并发控制和界面事件统一由主线程更新。"""
        with self.lock:
            if failed is not self.primary:
                return True
            if len(self.sources) <= 1:
                return False
            self.rows[failed["tag"]].update(ok=False, err=str(error)[:120])
            self.sources.remove(failed)
            self.primary = next((m for m in self.sources if m["tag"] not in self.stalled), self.sources[0])
            self.version += 1
            self.pending_reason = "failure"
            return True

    def apply_switch(self, dl, finished=False):
        with self.lock:
            if self.reported == self.version:
                return
            tag = self.primary["tag"]
            reason = self.pending_reason
            self.reported = self.version
        # 只复用同线路的失败档位记录，绝不把 A 的冷却、基准和重试次数交给 B。
        self.controller = Connections(self.controller.ceiling, self.initial)
        self.controller.deferred = self.trial_history.setdefault(tag, {})
        self._reset_clock(dl)
        dl.nconn = self.controller.target
        if not finished:
            dl.interrupt_stale_requests()
            if dl.q and not dl.stop.is_set():
                dl.start_workers()
        self.selected(dl, reason)

    def _switch(self, dl, reason):
        with self.lock:
            if self.version != self.reported or dl.stop.is_set():
                return False
            current = self.primary
            candidates = [m for m in self.sources if m is not current and m["tag"] not in self.stalled]
            if reason == "stall":
                # 刚换的线路无正文时，优先回到此前已经能传数据的线路。
                other = self.fallback if self.fallback in candidates else next(iter(candidates), None)
            else:
                other = next((m for m in candidates if m["tag"] not in self.tried), None)
            if not other:
                return False
            if reason == "stall":
                self.stalled.add(current["tag"])
                self.rows[current["tag"]].update(err="连续 3 秒无写入，已切换线路")
            else:
                self.fallback = current
            self.tried.add(current["tag"])
            self.primary = other
            self.version += 1
            self.pending_reason = reason
        self.apply_switch(dl)
        return True

    def poll(self, dl):
        if dl.stop.is_set():
            return
        if self.version != self.reported:
            self.apply_switch(dl)
            return
        if dl.paused.is_set() or self.last_pause != dl.pause_time:
            self._reset_clock(dl)
            self.controller.clear_window()
            return
        now = time.monotonic()
        # 线路无首包、旧基准已清空、或最后几个分片已全部发出时也能恢复。
        idle = now - max(self.watch_from, dl.last_write or 0)
        if (idle >= 3 and dl.ctr.n < self.remaining_at_start
                and self._switch(dl, "stall")):
            return
        if self.pool:
            cap, count = self.pool.budget(dl)
            if (cap, count) != (self.controller.ceiling, self.sharing):
                self.sharing = count
                old = self.controller
                self.controller = Connections(cap, self.initial)
                self.controller.deferred = old.deferred
                # 预算变化导致的速度波动不属于线路故障，不沿用旧基准。
                allowed = min(dl.nconn, cap)
                if allowed not in self.controller.steps:
                    self.controller.steps = sorted(self.controller.steps + [allowed])
                self.controller.index = self.controller.steps.index(allowed)
                self._reset_clock(dl, reset_stall=False)
                if dl.nconn != self.controller.target:
                    dl.nconn = self.controller.target
                    self.selected(dl, "budget")
                return
        elapsed = now - self.last_poll
        if elapsed < 1:
            return
        total = dl.ctr.n
        speed = max(0, total - self.last_size) / elapsed
        self.last_size, self.last_poll = total, now
        self.update(dl, speed, now)

    def update(self, dl, speed, now):
        errors = max(0, dl.retries - self.last_errors)
        self.last_errors = dl.retries
        limit = dl.limiter.rate / self.sharing if dl.limiter else 0
        # 分片全部在途或剩余量太少时，总速自然下降。此时只在无进度或请求失败时切线。
        if not dl.q or (self.remaining_at_start is not None and
                        self.remaining_at_start - dl.ctr.n <= max(32, 2 * dl.nconn) * M.MB):
            self.slow_windows = 0
            return
        # 用连续两个样本建立参照，忽略单次缓存突发，限速本身也不能触发换线。
        reference = min(self.peak, limit) if limit else self.peak
        falling = reference > 0 and speed < .45 * reference
        self.slow_windows = self.slow_windows + 1 if falling else 0
        self.peak = max(self.peak * .99, min(speed, self.previous))
        self.previous = speed
        if self.slow_windows >= 2:
            if self._switch(dl, "slow"):
                return
            self.peak = self.slow_windows = 0
        target = self.controller.observe(speed, len(dl.q), errors=errors, limit=limit,
                                         now=now, falling=falling)
        if target != dl.nconn:
            dl.nconn = target
            dl.start_workers()
            self.selected(dl, self.controller.reason)
