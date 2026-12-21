"""桌面下载共用的带宽与连接调度。只在真正传输时分配连接预算。"""
from collections import deque
import threading

from mirom import MB, RateLimiter


class TransferPool:
    def __init__(self, limit_mbps):
        self.lock = threading.Lock()
        self.storage_lock = threading.Lock()
        self.bucket = RateLimiter(limit_mbps * MB) if limit_mbps else None
        if self.bucket:
            self.bucket.capacity = max(1, self.bucket.rate / 10)
        self.turns = deque()
        self.files = {}
        self.waiters = {}
        self.members = {}

    def join(self, dl, cap, disk):
        with self.lock:
            if not self.members and self.bucket:
                self.bucket.reset()
            self.members[dl] = (cap, disk)
        return Share(self, dl)

    def leave(self, dl):
        with self.lock:
            self.members.pop(dl, None)

    def budget(self, dl):
        with self.lock:
            active = {d: limits for d, limits in self.members.items()
                      if d is dl or not (d.paused.is_set() or d.stop.is_set())}
        # 剩余分片少或触及单任务上限时，把空出的份额交给其它任务。
        slots = min(32, min(disk for cap, disk in active.values()))
        if self.bucket:
            slots = min(slots, max(len(active), int(self.bucket.rate / MB * 2)))
        # 先分给每次点击对应的任务，再在任务内均分，避免多选任务挤占独立任务。
        counts = {}
        for d in active:
            counts[d.group] = counts.get(d.group, 0) + 1
        # 低限速时也先为每个活动文件保留一个连接，避免分完后再补足导致超额。
        totals = counts.copy()
        grants = dict.fromkeys(active, 1)
        for _ in range(slots - len(active)):
            eligible = (d for d, (cap, _) in active.items() if grants[d] < cap)
            owner = min(eligible, key=lambda d: (totals[d.group], grants[d]), default=None)
            if owner is None:
                break
            totals[owner.group] += 1
            grants[owner] += 1
        return grants[dl], len(counts) * counts[dl.group]

    def _wake(self):
        if self.turns:
            dl = self.files[self.turns[0]][0]
            self.waiters[dl][0].set()

    def _enqueue(self, dl, turn):
        group = dl.group
        if group not in self.files:
            self.files[group] = deque()
            self.turns.append(group)
        if dl not in self.waiters:
            self.waiters[dl] = deque()
            self.files[group].append(dl)
        self.waiters[dl].append(turn)
        self._wake()

    def _release(self, dl, turn):
        group = dl.group
        queue = self.waiters[dl]
        queue.remove(turn)
        if turn.is_set():
            self.files[group].rotate(-1)
            self.turns.rotate(-1)
        if not queue:
            self.files[group].remove(dl)
            del self.waiters[dl]
        if not self.files[group]:
            self.turns.remove(group)
            del self.files[group]
        self._wake()

    def consume(self, dl, amount, stop):
        # 每个任务轮流取一小份。网络慢的任务没有在等待时，其它任务可以用满上限。
        while amount > 0:
            if stop.is_set():
                return False
            if dl.paused.is_set():
                stop.wait(.05)
                continue
            piece = min(amount, max(1, int(self.bucket.rate / 20)), 65536)
            turn = threading.Event()
            with self.lock:
                self._enqueue(dl, turn)
            try:
                while not turn.wait(.1):
                    if stop.is_set():
                        return False
                if dl.paused.is_set():
                    continue
                if not self.bucket.consume(piece, stop):
                    return False
                amount -= piece
            finally:
                with self.lock:
                    self._release(dl, turn)
        return True


class Share:
    """下载器的限速接口。等待时不持有调度锁，也不会阻塞其它任务的暂停或取消。"""
    def __init__(self, group, dl):
        self.group = group
        self.dl = dl
        self.rate = group.bucket.rate if group.bucket else 0

    def reset(self):
        # 新任务加入或单个任务恢复时，保留其它任务已累计的配额。
        with self.group.lock:
            if len(self.group.members) == 1:
                self.group.bucket.reset()

    def consume(self, count, stop):
        return self.group.consume(self.dl, count, stop)
