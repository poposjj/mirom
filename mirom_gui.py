# -*- coding: utf-8 -*-
"""3.0 的默认入口是 desktop.py。保留 --classic 供旧版界面回归。"""
if __name__ == "__main__":
    import sys as _sys
    if "--classic" not in _sys.argv:
        from desktop import main as _main
        _sys.exit(_main())
    _sys.argv.remove("--classic")

import json
from bisect import bisect_left
import math
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtCore import Qt, QTimer, QObject, Signal, Slot
from PySide6.QtGui import (QColor, QPalette, QTextCursor)
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QFrame, QSizePolicy, QMainWindow, QStatusBar, QTextEdit,
    QFileDialog, QDialog, QCheckBox, QSpinBox, QDoubleSpinBox, QDialogButtonBox,
    QFormLayout, QLineEdit, QPushButton,
)
import pyqtgraph as pg

from qfluentwidgets import (
    setTheme, Theme, setThemeColor,
    PushButton, PrimaryPushButton, TransparentPushButton, LineEdit,
    CardWidget, ProgressBar, BodyLabel, CaptionLabel,
    StrongBodyLabel, SegmentedWidget, TransparentToolButton, FluentIcon as FIF,
    InfoBar, InfoBarPosition, MessageBox,
)

from mirom import MiromEngine, VERSION as ENGINE_VERSION, BYLINE

# ═══════════════════════════ 设计令牌 (与引擎能力一一对应) ═══════════════════════════
APP_NAME = "mirom"
APP_TITLE = "小米 ROM 下载加速器"
# ★ 帮助菜单的目标地址。
#   之前这里是 REPO_URL = "https://github.com/" 和 README_URL = REPO_URL + "#readme"
#   ——纯占位符: 点「使用说明」只会打开 GitHub 首页, 「常见问题」的锚点也是假的,
#   用户点完一脸茫然, 只会觉得"帮助菜单是坏的"。现在指向真实仓库。
REPO_URL = "https://github.com/poposjj/WhiteBear-Downloader"
# ⚠ README_URL 必须是【不带任何 fragment 的裸地址】。
#   第一版写成 REPO_URL + "#readme" 之后, 再拼 "#三常见问题" 就变成了
#     https://github.com/poposjj/WhiteBear-Downloader#readme#三常见问题
#   —— 两个 # 片段, 浏览器只认第一个, 点「常见问题」永远停在页首。
#   要页首锚点的话用 README_TOP。
README_URL = REPO_URL
README_TOP = REPO_URL + "#readme"
ISSUES_URL = REPO_URL + "/issues/new"
RELEASES_URL = REPO_URL + "/releases"
# 锚点规则: GitHub 会去掉标题里的标点与空格, 剩下的中文/字母数字做 id。
#   "## 常见问题" -> #常见问题
# ⚠ 这几个值必须和 README.md 的标题【逐字对应】。
#   改 README 标题时这里要一起改 —— 否则帮助菜单会跳到页面顶部而不是对应章节:
#   链接本身不会报错, 只是默默失效 (实测踩过, README 改版后 5 个锚点废了 4 个)。
ANCHOR_USAGE = "#使用"
ANCHOR_FAQ = "#常见问题"
ANCHOR_HOWTO = "#内部实现"
ANCHOR_BG = "#这些结论是怎么来的"
ANCHOR_STRUCT = "#项目结构"
ANCHOR_BUILD = "#打包"
# 检查更新用: 仓库名 + API
REPO_SLUG = "poposjj/WhiteBear-Downloader"
WIN_W, WIN_H = 1280, 860

# ═══════════════════════════ 公告栏内容 ═══════════════════════════
# ⚠ 这里的文案随版本更新, 要和 CHANGELOG.md 的对应版本保持一致。
#
# 关于 ROM_SITE: 这是第三方 ROM 索引站点, 与小米 CDN 无关, 也不参与任何下载逻辑 ——
# 界面上只提供一个入口, 不抓取、不解析、不预填。下载走的始终是小米官方域名。
ROM_SITE = "https://xiaomirom.com/"
ROM_SITE_NAME = "小米 ROM 下载站"
ANNOUNCE_ITEMS = [
    "支持 HyperOS 完整包、增量包和线刷包的新文件名。只需粘贴 ROM 文件直链。",
    "修复同名文件跳过、断点恢复和校验失败重试。测速与下载分别显示结果。",
    "小包和限速任务减少预测速，分片写入前检查响应范围。"
]

C_PRIMARY      = "#1677CF"
C_PRIMARY_LT   = "#69B9FF"
C_GREEN        = "#39D353"
C_ORANGE       = "#F59E0B"
C_RED          = "#F85149"
C_CYAN         = "#2DD4BF"
C_GRAY         = "#A4B1C3"
DARK_BG        = "#11161E"      # 窗口底色 (必须显式刷进 QPalette, 见 MainWindow.__init__)
CARD_BG        = "#1A212C"      # 卡片/图表底色
TXT            = "#EBF1F9"      # 主文字色

# 各 CDN 线路在图上的固定配色 (图例/曲线/表格共用, 保证视觉一致)
LINE_COLORS = {"cdnorg": C_CYAN, "aliyun": C_ORANGE, "bn": C_GRAY,
               "bigota": "#BB97FA", "hugeota": "#EA8EB1"}

STAGES = [("probe", "探测节点"), ("tune", "并发调优"),
          ("download", "下载"), ("verify", "完整性校验")]

# 同名文件冲突时 MessageBox.done() 的返回值。
# 用 QDialog 标准码之外的大数字, 避免和 Accepted/Rejected 撞上。
CONFLICT_COPY = 1001
CONFLICT_FORCE = 1002
CONFLICT_SKIP = 1003
CONFLICT_CANCEL = 1004


def _copy_name(fname):
    """由原文件名推出一个副本名 (真正落盘前还会再查一次是否被占用)。"""
    stem, ext = os.path.splitext(fname)
    return "%s (1)%s" % (stem, ext)


# ═══════════════════════════ 图标 ═══════════════════════════
def _asset(name):
    """
    定位打包资源。三种运行方式都要能找到:
      ① PyInstaller onefile  -> sys._MEIPASS
      ② PyInstaller onedir   -> exe 所在目录 (assets 与 exe 同级)
      ③ 直接跑源码           -> 本文件所在目录
    ⚠ 漏掉任何一条的表现都是"源码里图标正常, 打包出来就没图标了"。
    """
    cands = []
    base = getattr(sys, "_MEIPASS", None)
    if base:
        cands.append(os.path.join(base, "assets", name))
    if getattr(sys, "frozen", False):
        cands.append(os.path.join(os.path.dirname(sys.executable), "assets", name))
    here = os.path.dirname(os.path.abspath(__file__))
    cands.append(os.path.join(here, "assets", name))
    for p in cands:
        if os.path.exists(p):
            return p
    return None


def app_icon():
    """
    返回 QIcon。优先用多分辨率 ico (Qt 会按控件大小自动挑最合适的一档,
    比拿一张 512 硬缩要清楚), 退而求其次用 png。
    ⚠ 必须在 QApplication 存在之后调用 —— QIcon/QPixmap 需要 GUI 环境。
    """
    from PySide6.QtGui import QIcon
    ico = _asset("logo.ico")
    if ico:
        ic = QIcon(ico)
        if not ic.isNull():
            return ic
    png = _asset("logo.png") or _asset("logo_256.png")
    if png:
        return QIcon(png)
    return QIcon()


def set_windows_app_id():
    """
    给本进程设一个显式的 AppUserModelID。

    ★ 为什么必须做: Windows 任务栏是按 AppUserModelID 给窗口分组的。不设的话,
      冻结出来的 exe 会继承宿主进程的 ID, 任务栏上显示的是【Python 的图标】,
      而且右键菜单里会挂着 python。设成自己的 ID 之后, 任务栏才会用我们
      setWindowIcon 设的那个图标。
      (开始菜单固定、任务栏固定也都依赖这个 ID 才认得是同一个程序。)
    """
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "mirom.xiaomi.rom.downloader.1")
    except Exception:
        pass


def _run_hidden_ps(script, timeout=25):
    """
    跑一段 PowerShell, 绝不弹黑框。

    ★ 这条规则对整个项目都成立, 而且是有用户报障背书的:
      "点测速等等还有很多按钮之后, 会弹出 PowerShell 又瞬间闪退"。
      根因: PyInstaller --windowed 出来的进程【没有控制台】, Windows 给
      powershell.exe 子进程新建一个 —— 就是那个一闪的黑框。
      所以任何 subprocess 调用都必须带 CREATE_NO_WINDOW + SW_HIDE。
    """
    import subprocess
    kw = dict(capture_output=True, text=True, timeout=timeout)
    if sys.platform.startswith("win"):
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0                      # SW_HIDE
            kw["startupinfo"] = si
        except Exception:
            pass
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
         "-ExecutionPolicy", "Bypass", "-Command", script], **kw)


def human(n):
    n = float(n)
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return "%.2f %s" % (n, u) if u != "B" else "%d B" % n
        n /= 1024.0


# ═══════════════════════════ 设置 (持久化) ═══════════════════════════
#  背景: 引擎支持 --conns / --max-conns / --limit / --proxy / --multi /
#  --no-verify / --retune / --no-prealloc 等一堆开关, 但旧界面上一个都够不着,
#  用户只能去命令行敲 —— 对一个"双击即用"的工具来说等于没有。
SETTINGS_PATH = os.path.join(os.path.expanduser("~"), ".mirom_gui.json")

# (键, 默认值, 类型) —— 类型必须写死并强转: 配置文件是面向用户的,
# 手改坏了也不能让界面崩 (同 load_tune 的教训)。
DEFAULT_SETTINGS = {
    "outdir": os.path.join(os.path.expanduser("~"), "Downloads", "Roms"),
    "conns": 0,            # 0 = 自动调优
    "max_conns": 256,
    "limit_mbps": 0.0,     # 0 = 不限速
    "proxy": "",
    "multi": False,        # 多线路聚合
    "verify": True,        # 完成后 MD5 校验
    "retune": False,       # 强制重新调优
    "prealloc": True,      # 预分配磁盘空间
    "insecure": False,     # 跳过证书校验
    # ⚠ 公告的"已读"标记必须登记在这里。
    #   load_settings() 只回填 DEFAULT_SETTINGS 里出现过的键 ——
    #   不登记的话, _dismiss_announce() 写进去的值在下次读取时被静默丢掉,
    #   表现就是"关掉公告, 重启又弹出来"。(测试抓到过)
    "announce_seen": "",   # 已关闭公告的版本号
}


# 只属于程序内部状态、不该出现在设置对话框里的键。
# 设置对话框的 values() 不返回它们, 测试断言"键集合完整"时也要排除。
INTERNAL_SETTINGS = ("announce_seen",)


def load_settings():
    """读设置。任何异常/类型不符都退回默认值, 绝不抛。"""
    s = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            return s
    except Exception:
        return s
    for k, dv in DEFAULT_SETTINGS.items():
        if k not in raw:
            continue
        v = raw[k]
        try:
            if isinstance(dv, bool):
                if isinstance(v, bool) or (type(v) is int and v in (0, 1)):
                    s[k] = bool(v)
                elif isinstance(v, str) and v.lower() in ("true", "false", "0", "1"):
                    s[k] = v.lower() in ("true", "1")
            elif isinstance(dv, int):
                s[k] = int(v)
            elif isinstance(dv, float):
                value = float(v)
                if math.isfinite(value):
                    s[k] = value
            elif isinstance(dv, str):
                if isinstance(v, str):
                    s[k] = v
        except (TypeError, ValueError, OverflowError):
            pass                      # 这一项用默认值, 不影响其它项
    # 夹到合法范围, 免得配置文件里写个 -1 把引擎搞出未定义行为
    s["conns"] = max(0, min(int(s["conns"]), 4096))
    s["max_conns"] = max(1, min(int(s["max_conns"]), 4096))
    s["limit_mbps"] = max(0.0, float(s["limit_mbps"]))
    if s["conns"] and s["conns"] > s["max_conns"]:
        s["max_conns"] = s["conns"]   # 手动值不该被自动上限压住
    return s


def save_settings(s):
    try:
        with open(SETTINGS_PATH + ".tmp", "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2, ensure_ascii=False)
        os.replace(SETTINGS_PATH + ".tmp", SETTINGS_PATH)
        return True
    except Exception:
        return False


def chip_qss(col, alpha=0.18, text=None):
    """
    生成"胶囊"样式。
    ⚠ 千万不要用 col + "2E" 拼 8 位十六进制! 实测踩过:
      CSS 是 #RRGGBBAA (alpha 在后), 而 Qt 的样式表按 #AARRGGBB 解析 (alpha 在前)。
      于是 "#69B9FF2E" 被当成 "alpha=0x4C 的 #A3E82E 绿色" —— 图例里
      "总速度"变成绿底、aliyun 变成红底红字几乎看不见。必须用 rgba()。
    """
    try:
        r = int(col[1:3], 16); g = int(col[3:5], 16); b = int(col[5:7], 16)
    except Exception:
        r = g = b = 128
    return "background:rgba(%d,%d,%d,%.2f);color:%s;" % (r, g, b, alpha, text or col)


def hms(s):
    if not s or s <= 0 or s > 86400 * 3:
        return "--:--"
    return time.strftime("%H:%M:%S", time.gmtime(s))


# ═══════════════════════════ 线程安全桥 ═══════════════════════════
class EngineSignals(QObject):
    """
    ⚠ 引擎的回调是在【后台线程】里被调用的。PySide6 规定:
      绝不能在非 GUI 线程里直接操作控件 —— 否则界面会随机崩溃/花屏。
      所以回调只做一件事: emit 一个 Signal。Qt 会自动用 QueuedConnection
      把槽函数排到主线程事件循环里执行, 这才是正确且安全的做法。
    """
    log = Signal(str)
    stage = Signal(str, str, int, int)
    meta = Signal(dict)
    prog = Signal(dict)
    done = Signal(dict)
    err = Signal(str)
    measure = Signal(dict)      # 探测/基准/爬坡的结构化结果 (导出 CSV 用)


# ═══════════════════════════ ① 折线图组件 ═══════════════════════════
class SpeedChart(CardWidget):
    """
    实时速度折线图 —— 软件的视觉核心。
    数据源: MiromEngine.on_progress 的 payload (2 点/秒)。
      speed  -> 总速度主曲线 (带渐变填充)
      lines  -> 各 CDN 线路瞬时速度 (细线, 可勾选)
      events -> 线路切换/重排等事件 (竖向虚线 + 标签)
    """
    # 保留整个任务的时序供导出，滚动视图只取当前窗口。
    def __init__(self, parent=None):
        super().__init__(parent)
        self.ts, self.tot = [], []
        self.per = {}                 # {tag: [v,...]}
        self.events = []              # [(ts, text)]
        self.window_sec = 60
        self.frozen = False
        self.peak = 0.0
        self.avg = 0.0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 10)
        lay.setSpacing(8)

        # ── 顶部: 标题 + 浮层指标 + 控件 ──
        top = QHBoxLayout()
        top.setSpacing(10)
        self.lab_title = StrongBodyLabel("传输速度")
        top.addWidget(self.lab_title)
        top.addSpacing(6)
        self.lab_live = QLabel("0.0 MB/s")
        self.lab_live.setStyleSheet(
            "font-size:19px;font-weight:700;color:%s;"
            "font-family:Consolas,'Courier New',monospace;" % C_PRIMARY_LT)
        top.addWidget(self.lab_live)
        self.lab_stat = QLabel("均值 --    峰值 --    抖动 --")
        self.lab_stat.setStyleSheet("color:%s;font-size:11px;" % C_GRAY)
        top.addWidget(self.lab_stat)
        top.addStretch(1)

        self.seg = SegmentedWidget()
        self.seg.setFixedHeight(28)
        for k, t in (("30", "30秒"), ("60", "60秒"), ("120", "2分钟"), ("all", "全程")):
            self.seg.addItem(k, t)
        self.seg.setCurrentItem("60")
        self.seg.currentItemChanged.connect(self._on_window)
        top.addWidget(self.seg)

        self.btn_freeze = TransparentToolButton(FIF.PAUSE)
        self.btn_freeze.setToolTip("冻结图表")
        self.btn_freeze.clicked.connect(self._toggle_freeze)
        top.addWidget(self.btn_freeze)
        lay.addLayout(top)
        # ── 图表本体 ──
        pg.setConfigOptions(antialias=True)
        self.pw = pg.PlotWidget()
        # ⚠ pyqtgraph 的 PlotWidget 是 QGraphicsView, 它的 viewport 背景不跟
        #   qfluentwidgets 的主题走 —— 实测即使在深色窗口里也仍是 Qt 默认的 #F0F0F0,
        #   在深色卡片上会突兀地亮一块。必须显式指定。
        self.pw.setBackground(CARD_BG)
        self.pw.showGrid(x=True, y=True, alpha=0.12)
        self.pw.setMouseEnabled(x=False, y=False)
        self.pw.hideButtons()
        self.pw.setMenuEnabled(False)
        self.pw.setMinimumHeight(176)
        ax_b = self.pw.getAxis("bottom")
        ax_l = self.pw.getAxis("left")
        for ax in (ax_b, ax_l):
            ax.setPen(pg.mkPen(C_GRAY, width=1))
            ax.setTextPen(pg.mkPen(C_GRAY))
        ax_l.setLabel(None)
        self.pw.setLabel("left", "MB/s", color=C_GRAY, size="9pt")
        self.pw.setLabel("bottom", "已用时间 (秒)", color=C_GRAY, size="9pt")
        lay.addWidget(self.pw, 1)

        # 主曲线: 粗线 + 渐变填充
        self.curve_total = self.pw.plot(pen=pg.mkPen(C_PRIMARY_LT, width=2.5))
        self.curve_zero = self.pw.plot(pen=None)
        self.fill = pg.FillBetweenItem(self.curve_total, self.curve_zero, brush=pg.mkBrush(76, 163, 232, 60))
        self.pw.addItem(self.fill)
        self.per_curves = {}
        # 平均速度参考线
        self.avg_line = pg.InfiniteLine(angle=0, pen=pg.mkPen("#FFFFFF", width=1,
                                                              style=Qt.DashLine))
        self.pw.addItem(self.avg_line)
        self._ev_lines = []
        # 空图时也要有个合理的坐标系, 否则 pyqtgraph 默认 -400~400 很难看
        self.pw.setYRange(0, 150, padding=0)
        self.pw.setXRange(0, 60, padding=0)

        # ── 图例: 可点击开关单条曲线 ──
        leg = QHBoxLayout()
        leg.setSpacing(6)
        leg.addWidget(CaptionLabel("图例"))
        self._legend = {}
        for tag, name, col in (("__total__", "总速度", C_PRIMARY_LT),
                               ("cdnorg", "cdnorg", LINE_COLORS["cdnorg"]),
                               ("aliyun", "aliyun", LINE_COLORS["aliyun"]),
                               ("bn", "bn", LINE_COLORS["bn"]),
                               ("bigota", "bigota", LINE_COLORS["bigota"]),
                               ("hugeota", "hugeota", LINE_COLORS["hugeota"]),
                               ("__avg__", "均值线", "#C9D1D9")):
            lb = QLabel("  %s  " % name)
            lb.setCursor(Qt.PointingHandCursor)
            lb.setFixedHeight(20)
            lb.setStyleSheet(chip_qss(col) + "border-radius:9px;font-size:11px;")
            lb.mousePressEvent = (lambda e, t=tag: self._toggle_series(t))
            self._legend[tag] = [lb, True, col]
            leg.addWidget(lb)
        leg.addStretch(1)
        lay.addLayout(leg)

    # ---- 演示波形 (仅用于 --shot 自检, 让空壳也能看出图表长什么样) ----
    def push_demo(self):
        from random import Random
        rng = Random(7)
        ev_at = {int(240 * 0.62): "并发下降", int(240 * 0.64): "追加 aliyun ×64"}
        for i in range(240):
            t = i * 0.5
            pct = i / 240.0
            if pct < 0.05:
                base = 30 + pct / 0.05 * 70
            elif 0.62 < pct < 0.70:
                base = 12 + (0.70 - pct) * 200
            elif pct > 0.94:
                base = 45 * (1 - (pct - 0.94) / 0.06) + 3
            else:
                base = 100 + 12 * math.sin(i / 7.0)
            tot = max(0.0, base + rng.uniform(-9, 11))
            cdn = max(0.0, tot * (0.985 if pct < 0.60 else 0.62))
            ali = max(0.0, tot - cdn) if pct >= 0.60 else max(0.0, tot * 0.015)
            self.push({"elapsed": t, "speed": tot,
                       "lines": {"cdnorg": cdn, "aliyun": ali, "bn": 0.2}})
            if i in ev_at:
                self.mark_event(ev_at[i])

    def _on_window(self, k):
        self.window_sec = None if k == "all" else int(k)
        if not self.frozen:
            self._redraw()

    def _toggle_freeze(self):
        self.frozen = not self.frozen
        self.btn_freeze.setIcon(FIF.PLAY if self.frozen else FIF.PAUSE)
        self.btn_freeze.setToolTip("继续刷新" if self.frozen else "冻结图表（仍记录测速数据）")
        if not self.frozen:
            self._redraw()

    def push(self, d):
        """接收一个引擎进度包"""
        t = d.get("elapsed", 0.0)
        self.ts.append(t)
        self.tot.append(d.get("speed", 0.0))
        for tag, v in (d.get("lines") or {}).items():
            self.per.setdefault(tag, [])
            # 补齐长度, 保证与 ts 对齐
            while len(self.per[tag]) < len(self.ts) - 1:
                self.per[tag].append(0.0)
            self.per[tag].append(v)
        for tag in self.per:
            while len(self.per[tag]) < len(self.ts):
                self.per[tag].append(0.0)
        self.peak = max(self.peak, self.tot[-1])
        if not self.frozen:
            self._redraw()

    def mark_event(self, text):
        """在曲线上打一条竖线 + 标签。用来标注'让位重排/追加线路'这类事件 ——
        用户一眼就能看出'什么时候换了线、换完之后有没有变快'。

        ⚠ 实测: 两个事件若挨得很近 (例如"并行度塌陷"和"追加线路"只差 1 秒),
          标签会互相覆盖, 前一条被压成半截 (实测出现 "⚠ 并" 这种残字)。
          所以按邻近事件数逐级错开纵向位置。
        """
        if not self.ts:
            return
        t = self.ts[-1]
        span = (self.window_sec or 60) / 8.0
        lvl = sum(1 for et, _ in self.events[-3:] if abs(t - et) < span)
        ypos = max(0.20, 0.75 - 0.17 * lvl)
        self.events.append((t, text))
        line = pg.InfiniteLine(
            pos=t, angle=90,
            pen=pg.mkPen(C_ORANGE, width=1, style=Qt.DashLine),
            label=text,
            labelOpts={"position": ypos, "color": C_ORANGE, "movable": False,
                       "fill": pg.mkBrush(58, 42, 12, 235),
                       "anchors": [(0.0, 1.0), (0.0, 1.0)]})
        self.pw.addItem(line)
        line.setVisible(not self.frozen)
        self._ev_lines.append(line)
        if len(self._ev_lines) > 20:
            old = self._ev_lines.pop(0)
            self.pw.removeItem(old)

    def _toggle_series(self, tag):
        ent = self._legend.get(tag)
        if not ent:
            return
        lb, on, col = ent
        on = not on
        self._legend[tag] = [lb, on, col]
        if on:
            lb.setStyleSheet(chip_qss(col) + "border-radius:9px;font-size:11px;")
        else:
            lb.setStyleSheet("background:rgba(128,128,128,0.12);color:%s;"
                             "border-radius:9px;font-size:11px;text-decoration:line-through;"
                             % C_GRAY)
        if tag == "__total__":
            self.curve_total.setVisible(on)
            self.fill.setVisible(on)
            self.curve_zero.setVisible(on)
        elif tag == "__avg__":
            self.avg_line.setVisible(on)
        elif tag in self.per_curves:
            self.per_curves[tag].setVisible(on)

    def _redraw(self):
        if not self.ts:
            return
        t_end = self.ts[-1]
        t0 = 0.0 if self.window_sec is None else max(0.0, t_end - self.window_sec)
        idx = bisect_left(self.ts, t0)
        xs = self.ts[idx:]
        ys = self.tot[idx:]
        if not xs:
            return
        self.curve_total.setData(xs, ys)
        self.curve_zero.setData([xs[0], xs[-1]], [0, 0])

        # 分线
        for tag, arr in self.per.items():
            if tag not in self.per_curves:
                self.per_curves[tag] = self.pw.plot(
                    pen=pg.mkPen(LINE_COLORS.get(tag, C_GRAY), width=1.2))
            self.per_curves[tag].setData(xs, arr[idx:])
            self.per_curves[tag].setVisible(self._legend.get(tag, [None, True, None])[1])

        # 事件竖线: 滚出窗口的就隐藏, 免得越积越多
        for (et, _), ln in zip(self.events[-len(self._ev_lines):], self._ev_lines):
            ln.setVisible(et >= t0)

        # Y 轴自适应 (留 15% 余量)
        ymax = max(ys) if ys else 1.0
        self.pw.setYRange(0, max(1.0, ymax * 1.15), padding=0)
        self.pw.setXRange(xs[0], max(xs[-1], xs[0] + 1), padding=0)

        cur = ys[-1]
        self.avg = sum(ys) / len(ys)
        self.avg_line.setValue(self.avg)
        self.lab_live.setText("%.1f MB/s" % cur)
        cv = 0.0
        if len(ys) > 1 and self.avg > 0:
            m = self.avg
            cv = (sum((v - m) ** 2 for v in ys) / len(ys)) ** 0.5 / m * 100
        self.lab_stat.setText("均值 %.1f   峰值 %.1f   抖动 CV %.0f%%"
                              % (self.avg, self.peak, cv))

    def reset(self):
        self.ts, self.tot, self.per, self.events = [], [], {}, []
        if self.frozen:
            self._toggle_freeze()
        self.avg = self.peak = 0.0
        self.avg_line.setValue(0)
        self.curve_total.setData([], [])
        self.curve_zero.setData([], [])
        for c in self.per_curves.values():
            self.pw.removeItem(c)
        self.per_curves.clear()
        for ln in self._ev_lines:
            self.pw.removeItem(ln)
        self._ev_lines = []
        self.pw.setYRange(0, 150, padding=0)
        self.pw.setXRange(0, 60, padding=0)
        self.lab_live.setText("0.0 MB/s")
        self.lab_stat.setText("均值 --    峰值 --    抖动 --")


# ═══════════════════════════ ② 镜像徽章 ═══════════════════════════
class MirrorBadge(QLabel):
    """显示本次实测的可用性和最终选择。"""

    def __init__(self, tag, note="", enabled=True, picked=False, parent=None):
        super().__init__(parent)
        bg, fg, mark = ("rgba(57,211,83,0.16)", "#7EE787", "已选") if picked else (
            "rgba(72,159,255,0.12)", "#9DCEFF", "可用")
        if not enabled:
            mark = "未使用"
        self.setText("  ●  %s   %s  " % (tag, mark))
        self.setToolTip(note or tag)
        if not enabled:
            self.setStyleSheet(
                "QLabel{background:rgba(120,120,120,0.10);color:#A6ABB3;"
                "border:1px solid rgba(120,120,120,0.18);border-radius:11px;"
                "padding:1px 8px;font-size:11px;}")
        else:
            border = ("2px solid %s" % C_PRIMARY_LT) if picked else "1px solid transparent"
            self.setStyleSheet(
                "QLabel{background:%s;color:%s;border:%s;border-radius:11px;"
                "padding:1px 8px;font-size:11px;}" % (bg, fg, border))
        self.setFixedHeight(23)


# ═══════════════════════════ ③ 阶段指示器 ═══════════════════════════
class StageIndicator(QWidget):
    """⓵ 探测 → ⓶ 调优 → ⓷ 下载 → ⓸ 校验"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cur = 0
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.dots, self.labs, self.bars = [], [], []
        for i, (_key, name) in enumerate(STAGES):
            d = QLabel(str(i + 1))
            d.setFixedSize(24, 24)
            d.setAlignment(Qt.AlignCenter)
            self.dots.append(d)
            lay.addWidget(d)
            lb = BodyLabel(name)
            lb.setContentsMargins(8, 0, 8, 0)
            self.labs.append(lb)
            lay.addWidget(lb)
            if i < len(STAGES) - 1:
                bar = QFrame()
                bar.setFixedHeight(2)
                bar.setMinimumWidth(48)
                bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                self.bars.append(bar)
                lay.addWidget(bar)
        self.set_stage(-1)

    def set_stage(self, idx, done_all=False, completed=None):
        self.cur = idx
        for i, (d, lb) in enumerate(zip(self.dots, self.labs)):
            finished = i in completed if completed is not None else done_all or i < idx
            if finished:
                d.setText("✓")
                d.setStyleSheet("QLabel{background:%s;color:#0B1220;border-radius:11px;"
                                "font-weight:bold;font-size:12px;}" % C_PRIMARY_LT)
                lb.setStyleSheet("color:palette(text);")
            elif i == idx:
                d.setText(str(i + 1))
                d.setStyleSheet("QLabel{background:transparent;color:%s;border:2px solid %s;"
                                "border-radius:11px;font-weight:bold;font-size:12px;}"
                                % (C_PRIMARY_LT, C_PRIMARY_LT))
                lb.setStyleSheet("color:%s;font-weight:bold;" % C_PRIMARY_LT)
            else:
                d.setText(str(i + 1))
                d.setStyleSheet("QLabel{background:transparent;color:%s;border:1px solid %s;"
                                "border-radius:11px;font-size:12px;}" % (C_GRAY, C_GRAY))
                lb.setStyleSheet("color:%s;" % C_GRAY)
        for i, bar in enumerate(self.bars):
            bar.setStyleSheet("background:%s;" % (C_PRIMARY_LT if i < idx else
                                                 "rgba(128,128,128,0.25)"))


# ═══════════════════════════ ④ 主窗口 ═══════════════════════════
class ConflictDialog(QDialog):
    """
    「已存在同名文件」对话框。

    ★ 为什么不用 qfluentwidgets 的 MessageBox:
      MessageBoxBase 在 __init__ 里已经把 yesButton.clicked 接到了自己的 accept(),
      也就是 done(Accepted=1)。我们若再 connect 一次去 done(自定义码), 两个槽都会跑,
      而【内置那个先连先跑】—— exec() 永远拿到 1, 自定义码永远读不到。
      结果就是"点下载副本没反应/点了却当取消处理"。
      自己写 QDialog 才能完全控制返回值。
    """

    def __init__(self, path_show, copy_name, parent=None):
        QDialog.__init__(self, parent)
        self.setWindowTitle("已存在同名文件")
        self.setMinimumWidth(560)
        self.result_code = CONFLICT_CANCEL
        self.setStyleSheet(
            "QDialog{background:%s;} QLabel{color:%s;}"
            "QPushButton{background:#3A3A40;color:%s;border:none;"
            "border-radius:4px;padding:7px 16px;}"
            "QPushButton:hover{background:#4A4A52;}"
            "QPushButton#primary{background:%s;}"
            "QPushButton#primary:hover{background:%s;}"
            % (DARK_BG, TXT, TXT, C_PRIMARY, C_PRIMARY_LT))

        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 14)
        v.setSpacing(10)

        t = QLabel("这个文件已经在下载目录里了")
        t.setStyleSheet("font-size:15px;font-weight:600;color:%s;" % TXT)
        v.addWidget(t)

        p = QLabel(path_show)
        p.setWordWrap(True)
        p.setStyleSheet("color:%s;font-size:12px;" % C_GRAY)
        v.addWidget(p)

        v.addSpacing(4)
        for text, code, desc in (
                ("下载副本", CONFLICT_COPY,
                 "保留原文件，另存为「%s」后照常下载" % copy_name),
                ("覆盖重下", CONFLICT_FORCE,
                 "删掉旧文件重新下一份，完成后照常校验"),
                ("跳过", CONFLICT_SKIP,
                 "不下载，只校验现有文件；通过就算完成")):
            b = QPushButton(text)
            b.setObjectName("primary" if code == CONFLICT_COPY else "x")
            b.clicked.connect(lambda _=False, c=code: self.done(c))
            d = QLabel(desc)
            d.setWordWrap(True)
            d.setStyleSheet("color:%s;font-size:12px;" % C_GRAY)
            row = QHBoxLayout()
            row.addWidget(b)
            row.addWidget(d, 1)
            v.addLayout(row)

        v.addSpacing(6)
        cancel = QPushButton("取消")
        cancel.clicked.connect(lambda: self.done(CONFLICT_CANCEL))
        crow = QHBoxLayout()
        crow.addStretch(1)
        crow.addWidget(cancel)
        v.addLayout(crow)

    def done(self, code):
        self.result_code = code
        QDialog.done(self, code)


class SettingsDialog(QDialog):
    """
    设置对话框。

    ★ 为什么必须补上:
      引擎有 --conns/--max-conns/--limit/--proxy/--multi/--no-verify/--retune/
      --no-prealloc 一整排开关, 但旧界面上一个都够不着 —— 对一个"双击即用"的
      工具来说, 等于这些能力不存在。小白用户不会去开命令行。
      这里的每一项都直接对应 MiromEngine 的一个构造参数, 不新造概念。

    用纯 QDialog + 显式深色调色板, 不用 qfluentwidgets 的 MessageBoxBase:
    后者的按钮布局是给"确认/取消"两句话设计的, 塞不下表单, 而且子类化时
    很容易踩到它的内部 objectName 约定。
    """

    def __init__(self, cur, parent=None):
        QDialog.__init__(self, parent)
        self.setWindowTitle("设置")
        self.setMinimumWidth(560)
        self.setStyleSheet(
            "QDialog{background:%s;} QLabel{color:%s;}"
            "QCheckBox{color:%s;} QLineEdit,QSpinBox,QDoubleSpinBox{"
            "background:#2D2D31;color:%s;border:1px solid #3F3F46;"
            "border-radius:4px;padding:4px 6px;}"
            "QPushButton{background:#3A3A40;color:%s;border:none;"
            "border-radius:4px;padding:6px 18px;}"
            "QPushButton:hover{background:#4A4A52;}"
            % (DARK_BG, TXT, TXT, TXT, TXT))
        self._cur = dict(cur)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setContentsMargins(18, 18, 18, 8)
        form.setSpacing(10)

        # ---- 下载目录 ----
        dirrow = QHBoxLayout()
        self.ed_dir = QLineEdit(self._cur.get("outdir", ""))
        btn_browse = QPushButton("浏览…")
        btn_browse.clicked.connect(self._pick_dir)
        dirrow.addWidget(self.ed_dir, 1)
        dirrow.addWidget(btn_browse)
        dirrow_w = QWidget()
        dirrow_w.setLayout(dirrow)
        dirrow.setContentsMargins(0, 0, 0, 0)
        form.addRow("下载目录", dirrow_w)

        # ---- 并发连接数 ----
        self.sp_conns = QSpinBox()
        self.sp_conns.setRange(0, 4096)
        self.sp_conns.setValue(int(self._cur.get("conns", 0)))
        self.sp_conns.setToolTip("0 = 自动调优 (推荐)。手动指定会跳过并发爬坡。")
        form.addRow("并发连接数", self.sp_conns)

        self.sp_maxconns = QSpinBox()
        self.sp_maxconns.setRange(1, 4096)
        self.sp_maxconns.setValue(int(self._cur.get("max_conns", 256)))
        self.sp_maxconns.setToolTip("自动调优时允许的最大连接数")
        form.addRow("自动调优上限", self.sp_maxconns)

        # ---- 限速 ----
        self.sp_limit = QDoubleSpinBox()
        self.sp_limit.setRange(0.0, 10000.0)
        self.sp_limit.setDecimals(2)
        self.sp_limit.setSingleStep(0.25)
        self.sp_limit.setValue(float(self._cur.get("limit_mbps", 0.0)))
        self.sp_limit.setSuffix(" MB/s")
        self.sp_limit.setToolTip("0 = 不限速。限制的是【总带宽】, 所有连接共享。")
        form.addRow("限速", self.sp_limit)

        # ---- 代理 ----
        self.ed_proxy = QLineEdit(self._cur.get("proxy", ""))
        self.ed_proxy.setPlaceholderText("留空沿用环境变量，例 http://127.0.0.1:7890")
        form.addRow("HTTP 代理", self.ed_proxy)

        # ---- 开关们 ----
        self.ck_multi = QCheckBox("多线路聚合（共享连接上限，实际效果因网络而异）")
        self.ck_multi.setChecked(bool(self._cur.get("multi", False)))
        form.addRow("", self.ck_multi)

        self.ck_verify = QCheckBox("下载完成后校验 MD5（强烈建议保持勾选）")
        self.ck_verify.setChecked(bool(self._cur.get("verify", True)))
        form.addRow("", self.ck_verify)

        self.ck_prealloc = QCheckBox("预分配磁盘空间（避免边下边碎片化，机械盘建议勾选）")
        self.ck_prealloc.setChecked(bool(self._cur.get("prealloc", True)))
        form.addRow("", self.ck_prealloc)

        self.ck_retune = QCheckBox("每次重新做并发调优（默认复用 24 小时内的测速结果）")
        self.ck_retune.setChecked(bool(self._cur.get("retune", False)))
        form.addRow("", self.ck_retune)

        self.ck_insecure = QCheckBox("跳过 TLS 证书校验（仅在公司中间人代理环境下才需要）")
        self.ck_insecure.setChecked(bool(self._cur.get("insecure", False)))
        form.addRow("", self.ck_insecure)

        tip = QLabel("提示：改完点「保存」即刻生效，下次下载使用。")
        tip.setStyleSheet("color:%s;font-size:12px;" % C_GRAY)
        form.addRow("", tip)

        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Save).setText("保存")
        btns.button(QDialogButtonBox.Cancel).setText("取消")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)

        root = QVBoxLayout(self)
        root.addLayout(form)
        root.addWidget(btns)

    def _pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择下载目录",
                                             self.ed_dir.text() or os.path.expanduser("~"))
        if d:
            self.ed_dir.setText(d)

    def values(self):
        """返回一份可以直接喂给 MiromEngine / save_settings 的字典。"""
        return {
            "outdir": self.ed_dir.text().strip() or DEFAULT_SETTINGS["outdir"],
            "conns": int(self.sp_conns.value()),
            "max_conns": int(self.sp_maxconns.value()),
            "limit_mbps": float(self.sp_limit.value()),
            "proxy": self.ed_proxy.text().strip(),
            "multi": bool(self.ck_multi.isChecked()),
            "verify": bool(self.ck_verify.isChecked()),
            "prealloc": bool(self.ck_prealloc.isChecked()),
            "retune": bool(self.ck_retune.isChecked()),
            "insecure": bool(self.ck_insecure.isChecked()),
        }


class MainWindow(QMainWindow):

    def __init__(self):
        super().__init__()
        # ⚠ outdir 必须在构造任何子控件【之前】定义 ——
        #   _build_info / _build_log 都会读它, 放到后面会直接 AttributeError。
        #   现在优先用用户保存过的设置 (首次运行时 load_settings 返回默认值)。
        self.cfg = load_settings()
        self.outdir = self.cfg["outdir"]
        self._refresh_folder()
        self.eng = None
        self._closing = False
        self._cancelling = False
        self._mirrors = []
        self._stages_seen = set()
        self.measure = {}
        # None = 弹窗问用户; 非 None 时代表"非交互模式下的预设选择"。
        # 由 --test-download 之类的自动化入口设置 —— 那种场景没有人能点弹窗,
        # 一旦弹出就是永久阻塞。
        self.auto_conflict = None

        setTheme(Theme.DARK)
        setThemeColor(C_PRIMARY)

        # ⚠ 关键修复: setTheme(DARK) 只更新了 qfluentwidgets 自己的控件
        #   (实测 LineEdit 内部确实是深色 #5D5D5D), 但 QMainWindow 的
        #   Qt 默认调色板仍是浅色 #F0F0F0 —— 于是半透明的 CardWidget
        #   透出浅底, 白色文字直接变成"隐形" (实测"仅测速"按钮完全看不见)。
        #   必须把窗口自身的 QPalette 也刷成深色, 主题标记与视觉才一致。
        pal = self.palette()
        for role, col in ((QPalette.Window, QColor(DARK_BG)),
                          (QPalette.Base, QColor(DARK_BG)),
                          (QPalette.Button, QColor(DARK_BG)),
                          (QPalette.Text, QColor(TXT)),
                          (QPalette.WindowText, QColor(TXT)),
                          (QPalette.ButtonText, QColor(TXT))):
            pal.setColor(role, col)
        self.setPalette(pal)
        self.setAutoFillBackground(True)

        self.setWindowTitle("%s — %s  %s" % (APP_NAME, APP_TITLE, BYLINE))
        # 标题栏左上角 + 任务栏。app 级也设了, 这里是双保险 ——
        # 万一有人把 MainWindow 嵌进别的宿主里, 它也有自己的图标。
        try:
            _ic = app_icon()
            if not _ic.isNull():
                self.setWindowIcon(_ic)
        except Exception:
            pass
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(WIN_W, int(screen.width() * 0.95)), min(WIN_H, int(screen.height() * 0.92)))
        self.setMinimumSize(920, 640)

        self._build_menubar()

        central = QWidget()
        central.setObjectName("central")
        # 用 objectName 限定作用域, 避免样式表往下污染子控件
        self.setStyleSheet(
            "#central{background:%s;} QLabel{color:%s;}"
            "QMenuBar,QMenu{background:%s;color:%s;}"
            "QMenuBar::item:selected,QMenu::item:selected{background:#384351;}"
            "QMenu::item:disabled{color:#88919b;}" % (DARK_BG, TXT, DARK_BG, TXT))
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 10, 14, 6)
        root.setSpacing(10)

        root.addWidget(self._build_input())
        self.info_card = self._build_info()
        self.info_card.hide()
        root.addWidget(self.info_card)
        root.addWidget(self._build_progress())
        self.chart = SpeedChart()
        root.addWidget(self.chart, 1)
        root.addWidget(self._build_log())

        self._build_statusbar()

        # ── 引擎桥接 ──
        self.sig = EngineSignals()
        self.sig.log.connect(self._on_log)
        self.sig.stage.connect(self._on_stage)
        self.sig.meta.connect(self._on_meta)
        self.sig.prog.connect(self._on_prog)
        self.sig.done.connect(self._on_done)
        self.sig.err.connect(self._on_err)
        self.sig.measure.connect(self._on_measure)
        self._wire()
        self._apply_idle()

    # ═══════════════════ 引擎接线 ═══════════════════
    def _wire(self):
        # 按钮、菜单和快捷键走同一组 QAction。
        for button, key in ((self.btn_go, "start"), (self.btn_probe, "probe"),
                            (self.btn_paste, "paste"), (self.btn_pause, "pause"),
                            (self.btn_cancel, "cancel")):
            action = self._commands[key]
            button.clicked.connect(action.trigger)
            action.changed.connect(lambda b=button, a=action: b.setEnabled(a.isEnabled()))
            button.setEnabled(action.isEnabled())

    def _paste(self):
        cb = QApplication.clipboard().text().strip()
        if cb:
            self.ed_url.setText(cb)
            InfoBar.success("已粘贴", cb[:72] + ("…" if len(cb) > 72 else ""),
                            duration=2200, position=InfoBarPosition.TOP_RIGHT, parent=self)

    def _set_controls(self, running, can_pause=False, can_cancel=False):
        self.ed_url.setReadOnly(running)
        self.ed_url.setClearButtonEnabled(not running)
        self.ed_md5.setReadOnly(running)
        self.ed_md5.setClearButtonEnabled(not running)
        for name, action in self._commands.items():
            enabled = {"pause": can_pause, "cancel": can_cancel}.get(name, not running)
            action.setEnabled(enabled and not self._cancelling)

    def _apply_idle(self):
        self._cancelling = False
        self._set_controls(False)
        self._show_pause(False)
        self.num_labels["speed"].setText("—")
        self.num_labels["eta"].setText("—")
        self.num_labels["conns"].setText("0")
        self.lb_conns.setText("连接 0")
        self.lb_net.setText("● 待机")
        self._refresh_folder()
        if self._closing:
            QTimer.singleShot(50, self.close)

    def _apply_running(self, probe=False):
        self._cancelling = False
        self._set_controls(True, can_cancel=True)
        self.lb_stage.setText("准备测速" if probe else "准备任务")
        self.lb_net.setText("● 准备中")

    def closeEvent(self, event):
        if self.eng and self.eng.is_alive():
            event.ignore()
            if not self._closing:
                self._closing = True
                self._cancel()
            QTimer.singleShot(250, self.close)
            return
        super().closeEvent(event)

    # ---------- 启动 ----------
    def _resolve_conflict(self, url, probe):
        """同名文件分别走只读校验、副本、强制重下或取消。"""
        if probe:
            return "go", None
        # 非交互模式 (--test-download 这类自动化入口): 没人能点弹窗。
        # 不处理的话进程会永远停在 box.exec() 上 —— 实测就是这么把 EXE 验收
        # 卡到超时的。此时按 auto_conflict 指定的选择走。
        if getattr(self, "auto_conflict", None) is not None:
            return self.auto_conflict
        try:
            from mirom import parse_url, state_path
            fname = parse_url(url)["file"]
        except Exception:
            return "go", None          # 解析不了就交给引擎去报错, 界面别抢答
        target = os.path.join(self.outdir, fname)
        if not os.path.exists(target):
            return "go", None
        if os.path.exists(state_path(target)):
            return "go", None          # 有断点 => 续传, 不是冲突

        # 目录名太长时弹窗会撑爆, 这里截断显示
        show = target if len(target) <= 68 else ("..." + target[-65:])
        box = ConflictDialog(show, _copy_name(fname), self)
        box.exec()
        rc = box.result_code
        if rc == CONFLICT_COPY:
            return "copy", _copy_name(fname)
        if rc == CONFLICT_FORCE:
            return "force", None
        if rc == CONFLICT_SKIP:
            return "verify", None
        return "cancel", None

    def _add_checksum(self, options):
        import re
        md5 = self.ed_md5.text().strip().lower()
        if not md5:
            return True
        if re.fullmatch("[0-9a-f]{32}", md5):
            options["md5"] = md5
            return True
        InfoBar.warning("MD5 格式有误", "请输入 32 位十六进制值，或清空此栏",
                        duration=3000, position=InfoBarPosition.TOP_RIGHT, parent=self)
        return False

    def _reset_task(self, probe):
        self.chart.reset()
        self.measure = {}
        self._mirrors = []
        self._stages_seen = set()
        self.info_card.hide()
        self.set_mirrors([])
        self._clear_log()
        self.bar.setValue(0)
        self.lb_pct.setText("0.0%")
        self.lb_bytes.setText("—")
        self.lb_disk.setText("磁盘 —")
        self.lb_path.setText(self.outdir)
        for label in (self.lb_dev, self.lb_rom_ver, self.lb_size, self.lb_md5):
            label.setText("—")
        for label in self.num_labels.values():
            label.setText("—")
        self.stages.set_stage(-1)
        self.lb_md5_state.setText("仅测速" if probe else "待校验")
        self.lb_md5_state.setStyleSheet("color:%s;" % C_GRAY)

    def _start(self, probe=False):
        url = self.ed_url.text().strip()
        if not url:
            self.ed_url.setFocus()
            InfoBar.warning("缺少链接", "请先粘贴一个小米 ROM 下载链接",
                            duration=2500, position=InfoBarPosition.TOP_RIGHT, parent=self)
            return
        if self.eng is not None and self.eng.is_alive():
            InfoBar.warning("正在运行", "已有任务在进行中, 请先取消",
                            duration=2500, position=InfoBarPosition.TOP_RIGHT, parent=self)
            return

        options = {"no_prealloc": not bool(self.cfg["prealloc"])}
        if not probe and not self._add_checksum(options):
            return
        act, save_as = self._resolve_conflict(url, probe)
        if act == "cancel":
            self._append_log("已取消，原文件未改动", C_ORANGE)
            return
        self._reset_task(probe)
        c = self.cfg
        self.eng = MiromEngine(
            url, outdir=self.outdir, probe=probe,
            conns=0 if probe else int(c["conns"]),
            max_conns=int(c["max_conns"]), limit_mbps=float(c["limit_mbps"]),
            proxy=c["proxy"] or None, verify=bool(c["verify"]), multi=bool(c["multi"]),
            retune=bool(c["retune"]), insecure=bool(c["insecure"]), force=act == "force",
            extra_args=dict(options, save_as=save_as, verify_only=act == "verify"))
        self._apply_running(probe)
        # 所有槽函数都在 GUI 线程运行。
        self.eng.on_log = lambda s: self.sig.log.emit(s)
        self.eng.on_stage = lambda k, l, i, n: self.sig.stage.emit(k, l, i, n)
        self.eng.on_meta = lambda d: self.sig.meta.emit(d)
        self.eng.on_progress = lambda d: self.sig.prog.emit(d)
        self.eng.on_done = lambda r: self.sig.done.emit(r)
        self.eng.on_error = lambda s: self.sig.err.emit(s)
        self.eng.on_measure = lambda d: self.sig.measure.emit(d)
        title = {"copy": "下载副本", "force": "覆盖重下", "verify": "只校验本地文件"}.get(act, "开始下载")
        self._append_log("[%s] %s" % (time.strftime("%H:%M:%S"), "仅测速" if probe else title))
        try:
            self.eng.start()
        except RuntimeError as exc:
            self._on_err(str(exc))

    # ---------- 主线程槽 ----------
    @Slot(str)
    def _on_log(self, s):
        self._append_log(s)
        for kw, label in (("让位最大的", "分片重排"),
                          ("追加线路", "追加线路"),
                          ("并行度塌陷", "并发下降"),
                          ("复用", "◆ 复用调优缓存")):
            if label and kw in s:
                self.chart.mark_event(label)
                break

    @Slot(str, str, int, int)
    def _on_stage(self, key, label, idx, total):
        if self._cancelling:
            return
        self._stages_seen.add(idx - 1)
        self.stages.set_stage(idx - 1, completed=self._stages_seen - {idx - 1})
        self.lb_stage.setText("阶段: %s" % label)
        self.lb_net.setText("● " + label)
        self._set_controls(True, can_pause=key == "download", can_cancel=key != "verify")

    @Slot(dict)
    def _on_meta(self, d):
        self.lb_size.setText("%s  (%s 字节)"
                             % (human(d.get("size", 0)), format(d.get("size", 0), ",")))
        self.lb_path.setText(d.get("out") or "仅测速，不写入文件")
        self.lb_md5.setText(d.get("md5_prefix") or "—")
        self.lb_md5.setToolTip(self.lb_md5.text())
        self.lb_path.setToolTip(self.lb_path.text())
        self.lb_dev.setText(d.get("device") or "—")
        self.lb_rom_ver.setText(d.get("version_dir") or "—")
        self.lb_rom_ver.setToolTip(self.lb_rom_ver.text())
        self.info_card.show()
        self._mirrors = d.get("mirrors", [])
        self.set_mirrors(self._mirrors)
        self.lb_disk.setText("磁盘 %s" % d.get("disk_text", "?"))
        if d.get("out"):
            self._append_log("[%s] 目标文件: %s" % (time.strftime("%H:%M:%S"), d.get("out", "")))

    @Slot(dict)
    def _on_prog(self, d):
        pct = d.get("pct", 0.0)
        self.bar.setValue(int(pct))
        self.lb_pct.setText("%.1f%%" % pct)
        self.lb_bytes.setText("%s / %s" % (human(d.get("done", 0)), human(d.get("total", 0))))
        L = self.num_labels
        L["speed"].setText("%.1f" % d.get("speed", 0.0))
        L["avg"].setText("%.1f" % d.get("avg", 0.0))
        L["peak"].setText("%.1f" % d.get("peak", 0.0))
        L["elapsed"].setText(hms(d.get("elapsed", 0)))
        L["eta"].setText(hms(d.get("eta", 0)))
        L["conns"].setText("%d" % d.get("conns", 0))
        self.lb_conns.setText("连接 %d (活跃 %d)"
                              % (d.get("conns", 0), d.get("active", 0)))
        self.chart.push(d)

    @Slot(dict)
    def _on_measure(self, d):
        """接收引擎送来的结构化测量结果 (探测/基准/爬坡)。"""
        self.measure = d
        if d.get("chosen") and self._mirrors:
            self.set_mirrors(self._mirrors, picked=d["chosen"].get("tag"))

    @Slot(dict)
    def _on_done(self, r):
        self._apply_idle()
        ok = r.get("ok", False)
        mode, verification = r.get("mode"), r.get("verification")
        color = C_GRAY
        badge = "未校验"
        if r.get("cancelled"):
            title = "已取消"
            message = "已保留断点，可继续下载" if r.get("resumable") else "任务已停止"
        elif verification == "failed":
            badge = title = "校验失败"
            color = C_ORANGE
            message = "原文件未改动" if mode == "verify_only" else "请重新下载完整文件"
        elif verification == "unavailable":
            badge = title = "无法校验"
            message = "本地文件不存在或文件名缺少 MD5 前缀，未下载"
        elif not ok:
            title, message = "任务失败", "请查看日志了解原因"
        elif mode == "probe":
            title, message, badge = "测速完成", "可通过工具菜单导出测速结果", "仅测速"
        elif verification == "passed":
            title = "本地文件校验通过" if mode in ("existing", "verify_only") else "下载完成"
            full = r.get("full_md5")
            message = "完整 MD5 一致" if full else "文件名中的 MD5 前缀一致"
            badge, color = ("完整 MD5 已校验" if full else "MD5 前缀已校验"), C_GREEN
        else:
            title, message = "下载完成", "未执行 MD5 校验"
        if ok and mode != "probe":
            self.bar.setValue(100)
            self.lb_pct.setText("100%")
        if mode == "probe":
            self.lb_pct.setText("—")
        if mode != "probe" and r.get("out"):
            self.info_card.show()
            self.lb_path.setText(r["out"])
            self.lb_path.setToolTip(r["out"])
        self.stages.set_stage(-1, completed=self._stages_seen if ok else set())
        self.lb_stage.setText(title)
        self._append_log("%s · %s" % (title, message), color)
        self.lb_md5_state.setText(badge)
        self.lb_md5_state.setStyleSheet("color:%s;" % color)
        show = InfoBar.success if ok else InfoBar.warning
        show(title, message, duration=4000, position=InfoBarPosition.TOP_RIGHT, parent=self)

    @Slot(str)
    def _on_err(self, s):
        self._apply_idle()
        self.lb_stage.setText("任务失败")
        self.lb_md5_state.setText("未完成")
        self.stages.set_stage(-1)
        self._append_log(s, C_RED)
        InfoBar.error("出错", s.split("\n")[0][:160],
                      duration=6000, position=InfoBarPosition.TOP_RIGHT, parent=self)

    # ---------- 交互 ----------
    def _show_pause(self, paused):
        text = "继续" if paused else "暂停"
        self.btn_pause.setText(text)
        self.btn_pause.setIcon(FIF.PLAY if paused else FIF.PAUSE)
        self._commands["pause"].setText(text)

    def _toggle_pause(self):
        if self.eng and self._commands["pause"].isEnabled():
            action = self.eng.resume if self.eng.is_paused() else self.eng.pause
            if action():
                self._show_pause(self.eng.is_paused())
                self.lb_net.setText("● 已暂停" if self.eng.is_paused() else "● 下载")

    def _cancel(self):
        if self.eng and self.eng.is_alive() and not self._cancelling:
            self._cancelling = True
            self._set_controls(True)
            self.eng.cancel()
            self.lb_net.setText("正在停止")
            self._append_log("已请求停止，正在等待任务收尾", C_ORANGE)

    # ---------- 顶部菜单 ----------
    def _build_menubar(self):
        mb = self.menuBar()
        mb.setNativeMenuBar(False)
        self._commands = {}
        keys = {"开始下载": "start", "仅测速": "probe", "暂停 / 继续": "pause",
                "取消": "cancel", "从剪贴板粘贴链接": "paste"}
        locked = {"下载设置…", "选择下载目录…", "下载目录…", "重置为默认设置",
                  "清空调优缓存", "运行引擎自检", "诊断报告 (反馈问题时发这个)", "导出诊断报告"}
        def menu(title, items):
            m = mb.addMenu(title)
            for it in items:
                if it is None:
                    m.addSeparator()
                    continue
                text, shortcut, cb = it
                act = m.addAction(text)
                if text in keys or text in locked:
                    self._commands[keys.get(text, text)] = act
                if shortcut:
                    act.setShortcut(shortcut)
                if text == "开机自动启动":
                    # 勾选态要反映真实状态 (启动文件夹里到底有没有那个 lnk),
                    # 不能只是点一下翻一下 —— 用户手删了启动项之后菜单会骗人。
                    act.setCheckable(True)
                    act.setChecked(self._autostart_on())
                    self._act_autostart = act
                if cb:
                    act.triggered.connect(cb)
            return m

        menu("文件(&F)", [("定位到链接输入框", "Ctrl+L", self._select_all),
                          ("从剪贴板粘贴链接", "Ctrl+V", self._paste),
                          ("选择下载目录…", None, self._choose_dir),
                          ("打开下载目录", "Ctrl+O", self._open_dir), None,
                          ("退出", "Ctrl+Q", self.close)])
        menu("编辑(&E)", [("复制链接", None, lambda: QApplication.clipboard().setText(
                              self.ed_url.text())),
                          ("全选链接", "Ctrl+A", self._select_all),
                          ("清空日志", None, self._clear_log), None,
                          ("复制全部日志", None, self._copy_log)])
        menu("下载(&D)", [("开始下载", "F5", lambda: self._start(False)),
                          ("仅测速", None, lambda: self._start(True)),
                          ("暂停 / 继续", "F6", self._toggle_pause),
                          ("取消", "Esc", self._cancel), None,
                          ("断点续传说明", None, self._about_resume)])
        menu("设置(&S)", [("下载设置…", "Ctrl+,", self._open_settings), None,
                          ("下载目录…", None, self._choose_dir),
                          ("打开下载目录", None, self._open_dir), None,
                          ("创建桌面快捷方式", None, self._make_desktop_shortcut),
                          ("开机自动启动", None, self._toggle_autostart), None,
                          ("重置为默认设置", None, self._reset_settings), None,
                          ("打开调优缓存", None, self._open_tune),
                          ("清空调优缓存", None, self._clear_tune)])
        menu("工具(&T)", [("运行引擎自检", None, self._run_selftest),
                          ("导出本次测速数据 CSV", None, self._export_csv), None,
                          ("诊断报告 (反馈问题时发这个)", None, self._save_diag)])
        menu("帮助(&H)", [
            ("离线使用说明", "F1", self._open_local_doc),
            ("在线文档", None, lambda: self._open_url(README_URL, "在线文档")),
            ("使用教程", None,
             lambda: self._open_url(README_URL + ANCHOR_USAGE, "使用教程")),
            ("常见问题", None,
             lambda: self._open_url(README_URL + ANCHOR_FAQ, "常见问题")),
            None,
            ("内部实现", None,
             lambda: self._open_url(README_URL + ANCHOR_HOWTO, "内部实现")),
            ("实测记录", None,
             lambda: self._open_url(README_URL + ANCHOR_BG, "实测记录")),
            ("项目结构", None,
             lambda: self._open_url(README_URL + ANCHOR_STRUCT, "项目结构")),
            ("打包说明", None,
             lambda: self._open_url(README_URL + ANCHOR_BUILD, "打包说明")),
            None,
            ("检查更新", None, self._check_update),
            ("打开下载页", None, lambda: self._open_url(RELEASES_URL, "下载页")),
            ("反馈问题 / 提建议", None, lambda: self._open_url(ISSUES_URL, "反馈问题")),
            ("项目主页", None, lambda: self._open_url(REPO_URL, "项目主页")),
            None,
            ("导出诊断报告", None, self._save_diag),
            ("打开下载目录", None, self._open_dir),
            None,
            ("关于 mirom", None, self._about)])

    # ---------- 链接输入区 ----------
    def _build_announce(self, parent_layout):
        """
        公告栏。

        内容两件事: 第三方 ROM 索引站点入口, 以及本版相对上一版修复的问题。
        折叠成一行, 点开展开明细, 右侧可关闭; 关闭状态按版本号记忆 ——
        同一个版本关掉之后就不再出现, 升级到新版本会重新显示。
        """
        seen = str(self.cfg.get("announce_seen", ""))
        if seen == ENGINE_VERSION:
            self.announce = None
            return

        box = QFrame()
        box.setObjectName("announce")
        box.setStyleSheet(
            "#announce{background:%s;border:1px solid %s;border-radius:8px;}"
            % (DARK_BG, DARK_BG))
        outer = QVBoxLayout(box)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        head = QHBoxLayout()
        head.setSpacing(8)
        # 站点入口做成可点文字 —— 用户看一眼就知道去哪找 ROM
        site = QLabel('<a href="%s" style="color:%s;text-decoration:none;">%s</a>'
                      % (ROM_SITE, C_PRIMARY_LT, ROM_SITE_NAME))
        site.setOpenExternalLinks(False)
        site.linkActivated.connect(lambda _u: self._open_url(ROM_SITE, ROM_SITE_NAME))
        site.setToolTip(ROM_SITE)
        site.setCursor(Qt.PointingHandCursor)
        site.setStyleSheet("font-size:12px;font-weight:600;")
        head.addWidget(site)

        head.addStretch(1)

        self.btn_ann_toggle = TransparentPushButton("新版变化")
        self.btn_ann_toggle.clicked.connect(self._toggle_announce)
        head.addWidget(self.btn_ann_toggle)

        btn_close = TransparentToolButton(FIF.CLOSE)
        btn_close.setToolTip("关闭公告（本版本不再显示）")
        btn_close.clicked.connect(self._dismiss_announce)
        head.addWidget(btn_close)
        outer.addLayout(head)

        self.ann_body = QWidget()
        bl = QVBoxLayout(self.ann_body)
        bl.setContentsMargins(24, 6, 0, 0)
        bl.setSpacing(3)
        for it in ANNOUNCE_ITEMS:
            lb = CaptionLabel("· " + it)
            lb.setWordWrap(True)
            lb.setStyleSheet("color:%s;" % TXT)
            bl.addWidget(lb)
        self.ann_body.setVisible(False)
        outer.addWidget(self.ann_body)

        parent_layout.addWidget(box)
        self.announce = box

    def _toggle_announce(self):
        if self.announce is None:
            return
        # ⚠ 判定"当前是展开还是收起"必须用 isHidden(), 不能用 isVisible():
        #   父窗口尚未 show() 时, isVisible() 对任何子控件都返回 False,
        #   于是每次点都算"当前是收起" → 只会展开, 永远收不起来。
        #   (自测里被抓到过。)
        show = self.ann_body.isHidden()
        self.ann_body.setVisible(show)
        self.btn_ann_toggle.setText("收起" if show else "新版变化")

    def _dismiss_announce(self):
        if self.announce is None:
            return
        self.announce.setVisible(False)
        self.cfg["announce_seen"] = ENGINE_VERSION
        save_settings(self.cfg)
        self.announce = None

    def _action_button(self, label, key):
        button = TransparentPushButton(label)
        action = self._commands[key]
        button.clicked.connect(action.trigger)
        action.changed.connect(lambda: button.setEnabled(action.isEnabled()))
        return button

    def _build_input(self):
        panel = QWidget()
        area = QVBoxLayout(panel)
        area.setContentsMargins(0, 0, 0, 0)
        area.setSpacing(8)
        top = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(22, 22))
        logo.setFixedSize(22, 22)
        top.addWidget(logo)
        title = QLabel("mirom")
        title.setStyleSheet("font-size:20px;font-weight:700;color:#F5F8FC;")
        top.addWidget(title)
        subtitle = CaptionLabel("小米 ROM 下载器    v" + ENGINE_VERSION)
        subtitle.setStyleSheet("color:" + C_GRAY)
        top.addWidget(subtitle)
        top.addStretch(1)
        self._build_announce(top)
        self.btn_settings = self._action_button("下载设置", "下载设置…")
        self.btn_settings.setIcon(FIF.SETTING)
        self.btn_settings.setToolTip("下载设置  Ctrl+,")
        top.addWidget(self.btn_settings)
        area.addLayout(top)

        card = CardWidget()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 10)
        layout.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.ed_url = LineEdit()
        self.ed_url.setClearButtonEnabled(True)
        self.ed_url.setMinimumHeight(38)
        self.ed_url.setAccessibleName("ROM 文件直链")
        self.ed_url.setPlaceholderText("粘贴 ROM 文件直链（.zip 或 .tgz），按 Enter 开始下载")
        self.ed_url.returnPressed.connect(self._commands["start"].trigger)
        row.addWidget(self.ed_url, 1)
        self.btn_paste = TransparentToolButton(FIF.PASTE)
        self.btn_paste.setToolTip("粘贴链接  Ctrl+V")
        self.btn_paste.setAccessibleName("粘贴链接")
        row.addWidget(self.btn_paste)
        self.btn_probe = PushButton("仅测速")
        self.btn_probe.setFixedSize(94, 38)
        self.btn_probe.setToolTip("测试可用节点，不创建 ROM 文件")
        row.addWidget(self.btn_probe)
        self.btn_go = PrimaryPushButton("开始下载")
        self.btn_go.setFixedSize(120, 38)
        self.btn_go.setToolTip("开始下载  F5")
        row.addWidget(self.btn_go)
        layout.addLayout(row)

        options = QHBoxLayout()
        options.setSpacing(4)
        options.addWidget(CaptionLabel("保存到"))
        self.folder = QLabel()
        self.folder.setMinimumWidth(60)
        self.folder.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.folder.setStyleSheet("color:" + C_GRAY)
        self.folder.setTextFormat(Qt.PlainText)
        options.addWidget(self.folder, 1)
        self.btn_folder = self._action_button("更改", "选择下载目录…")
        options.addWidget(self.btn_folder)
        self.btn_open = TransparentPushButton("打开目录")
        self.btn_open.setToolTip("打开下载目录  Ctrl+O")
        self.btn_open.clicked.connect(self._open_dir)
        options.addWidget(self.btn_open)
        options.addSpacing(14)
        self.ed_md5 = LineEdit()
        self.ed_md5.setAccessibleName("可选的完整 MD5")
        self.ed_md5.setPlaceholderText("完整 MD5（可选，32 位）")
        self.ed_md5.setToolTip("填写后优先校验完整 MD5。更换链接会清空此栏。")
        self.ed_md5.setFixedWidth(316)
        self.ed_md5.setClearButtonEnabled(True)
        self.ed_url.textChanged.connect(self.ed_md5.clear)
        self.ed_md5.returnPressed.connect(self._commands["start"].trigger)
        options.addWidget(self.ed_md5)
        layout.addLayout(options)
        area.addWidget(card)
        self.badge_box = QHBoxLayout()
        self.badge_box.setSpacing(6)
        self.badge_box.addStretch(1)
        area.addLayout(self.badge_box)
        return panel

    def _refresh_folder(self):
        if hasattr(self, "folder"):
            self.folder.setText(self.folder.fontMetrics().elidedText(
                self.outdir, Qt.ElideMiddle, max(60, self.folder.width() - 6)))
            self.folder.setToolTip(self.outdir)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self._refresh_folder)

    def set_mirrors(self, mirrors, picked=None):
        lay = self.badge_box
        while lay.count() > 1:
            it = lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        disabled = 0
        for m in mirrors:
            if not m.get("enabled", True):
                disabled += 1
            lay.insertWidget(lay.count() - 1,
                             MirrorBadge(m["tag"],
                                         m.get("note", ""), m.get("enabled", True),
                                         picked == m["tag"]))
        if disabled:
            note = CaptionLabel("未使用 %d 个节点" % disabled)
            note.setStyleSheet("color:%s;" % C_GRAY)
            lay.insertWidget(lay.count() - 1, note)

    # ---------- 文件信息卡片 ----------
    def _build_info(self):
        card = CardWidget()
        card.setFixedHeight(74)
        g = QGridLayout(card)
        g.setContentsMargins(18, 10, 18, 10)
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(6)

        # 标签与值【同一行】—— 早先按"标签在上/值在下"排 4 行, 78px 根本装不下,
        # 实测文字直接叠在一起。改成同一行后 2 行就够, 且更易扫读。
        def pair(row, col, title, value, color=None, mono=False, bold=False):
            t = CaptionLabel(title)
            t.setStyleSheet("color:%s;" % C_GRAY)
            t.setFixedWidth(34)
            v = BodyLabel(value)
            css = "color:%s;" % TXT
            if color:
                css += "color:%s;" % color
            if mono:
                css += "font-family:Consolas,'Courier New',monospace;"
            if bold:
                css += "font-weight:600;"
            v.setStyleSheet(css)
            v.setMinimumWidth(30)
            v.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            g.addWidget(t, row, col * 2)
            g.addWidget(v, row, col * 2 + 1)
            return v

        self.lb_dev = pair(0, 0, "机型", "—", bold=True)
        self.lb_rom_ver = pair(1, 0, "版本", "—", color=C_GRAY)
        self.lb_size = pair(0, 1, "大小", "—", bold=True)
        self.lb_path = pair(1, 1, "输出", self.outdir, color=C_GRAY)
        self.lb_md5 = pair(0, 2, "MD5", "—", mono=True)

        st = CaptionLabel("待校验")
        st.setStyleSheet("color:%s;" % C_GRAY)
        g.addWidget(st, 1, 4, 1, 2)
        self.lb_md5_state = st

        g.setColumnStretch(1, 3)
        g.setColumnStretch(3, 4)
        g.setColumnStretch(5, 2)
        return card

    @staticmethod
    def _vline():
        f = QFrame()
        f.setFixedWidth(1)
        f.setStyleSheet("background:rgba(128,128,128,0.22);")
        return f

    # ---------- 进度区 ----------
    def _build_progress(self):
        card = CardWidget()
        v = QVBoxLayout(card)
        v.setContentsMargins(18, 12, 18, 12)
        v.setSpacing(10)

        srow = QHBoxLayout()
        self.stages = StageIndicator()
        srow.addWidget(self.stages, 1)
        self.btn_pause = PushButton("暂停")
        self.btn_pause.setIcon(FIF.PAUSE)
        self.btn_pause.setToolTip("暂停或继续下载  F6")
        self.btn_pause.setFixedSize(90, 32)
        self.btn_cancel = PushButton("取消")
        self.btn_cancel.setIcon(FIF.CLOSE)
        self.btn_cancel.setToolTip("取消任务并尝试保留断点  Esc")
        self.btn_cancel.setFixedSize(90, 32)
        srow.addWidget(self.btn_pause)
        srow.addWidget(self.btn_cancel)
        v.addLayout(srow)

        # 进度条独占一行, 百分比内嵌在条内左侧, 字节数放条右侧独立区域
        prow = QHBoxLayout()
        prow.setSpacing(12)
        barwrap = QWidget()
        bl = QVBoxLayout(barwrap)
        bl.setContentsMargins(0, 0, 0, 0)
        self.bar = ProgressBar()
        self.bar.setValue(0)
        self.bar.setFixedHeight(8)
        bl.addWidget(self.bar)
        prow.addWidget(barwrap, 1)

        nums = QVBoxLayout()
        nums.setSpacing(0)
        self.lb_pct = QLabel("0.0%")
        self.lb_pct.setStyleSheet("font-size:17px;font-weight:700;color:%s;" % C_PRIMARY_LT)
        self.lb_pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lb_pct.setMinimumWidth(90)
        nums.addWidget(self.lb_pct)
        self.lb_bytes = CaptionLabel("— / —")
        self.lb_bytes.setStyleSheet("color:%s;" % C_GRAY)
        self.lb_bytes.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lb_bytes.setMinimumWidth(155)
        nums.addWidget(self.lb_bytes)
        prow.addLayout(nums)
        v.addLayout(prow)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setContentsMargins(0, 4, 0, 0)
        self.num_labels = {}
        # 初值一律给 "—", 不要放假数据 —— 否则用户首次启动会以为已经下了一半
        keys = [("speed", "当前速度", "—", "MB/s"), ("avg", "平均速度", "—", "MB/s"),
                ("peak", "峰值速度", "—", "MB/s"), ("elapsed", "已用时间", "—", ""),
                ("eta", "剩余时间", "—", ""), ("conns", "连接数", "—", "")]
        for i, (k, name, val, unit) in enumerate(keys):
            b = QVBoxLayout()
            b.setSpacing(0)
            t = CaptionLabel(name)
            t.setStyleSheet("color:%s;" % C_GRAY)
            b.addWidget(t)
            rr = QHBoxLayout()
            rr.setSpacing(4)
            vv = QLabel(val)
            vv.setStyleSheet("color:#EFF3F8;font-size:22px;font-family:Consolas,'Courier New',monospace;"
                             "font-weight:600;")
            rr.addWidget(vv)
            if unit:
                u = CaptionLabel(unit)
                u.setStyleSheet("color:%s;" % C_GRAY)
                rr.addWidget(u)
            rr.addStretch(1)
            b.addLayout(rr)
            wrap = QWidget(); wrap.setLayout(b)
            grid.addWidget(wrap, 0, i)
            self.num_labels[k] = vv
        v.addLayout(grid)
        return card

    # ---------- 日志区 ----------
    def _build_log(self):
        card = CardWidget()
        card.setFixedHeight(136)
        v = QVBoxLayout(card)
        v.setContentsMargins(14, 8, 14, 8)
        v.setSpacing(4)
        head = QHBoxLayout()
        head.addWidget(StrongBodyLabel("运行日志"))
        head.addStretch(1)
        self.seg_log = SegmentedWidget()
        self.seg_log.setFixedHeight(26)
        for k, t in (("all", "全部"), ("warn", "仅警告"), ("err", "仅错误")):
            self.seg_log.addItem(k, t)
        self.seg_log.setCurrentItem("all")
        head.addWidget(self.seg_log)
        self.btn_copy_log = TransparentPushButton("复制全部")
        self.btn_copy_log.clicked.connect(self._copy_log)
        head.addWidget(self.btn_copy_log)
        self.btn_export = TransparentPushButton("导出 CSV")
        self.btn_export.clicked.connect(self._export_csv)
        head.addWidget(self.btn_export)
        v.addLayout(head)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.document().setMaximumBlockCount(500)
        self.log_view.setFrameShape(QFrame.NoFrame)
        self.log_view.setLineWrapMode(QTextEdit.NoWrap)
        self.log_view.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.log_view.setStyleSheet(
            "QTextEdit{background:transparent;border:none;"
            "font-family:Consolas,'Courier New',monospace;font-size:11px;}")
        v.addWidget(self.log_view, 1)
        # ⚠ 日志过滤必须接信号, 否则就是一个点了没反应的死控件 (实测被抓出来)。
        self._log_filter = "all"
        self._log_lines = []
        self.seg_log.currentItemChanged.connect(self._on_log_filter)
        self._append_log("[%s] mirom %s —— 小米 ROM 下载加速器已就绪"
                         % (time.strftime("%H:%M:%S"), ENGINE_VERSION), C_GREEN)
        self._append_log("[%s] 下载目录: %s" % (time.strftime("%H:%M:%S"), self.outdir))
        self._append_log("粘贴文件直链后，可先测速，也可以直接下载。")
        return card

    # ---------- 日志 ----------
    LEVELS = ("info", "warn", "err")

    def _log_level(self, line):
        if any(k in line for k in ("❌", "失败", "错误", "Traceback", "异常")):
            return "err"
        if "⚠" in line:
            return "warn"
        return "info"

    def _fmt_log(self, line, color):
        import html as _h
        if color is None:
            color = {"warn": C_ORANGE, "err": C_RED}.get(self._log_level(line))
            if color is None and ("✅" in line or "全部完成" in line):
                color = C_GREEN
        if color and line.startswith("[") and "]" in line:
            i = line.index("]") + 1
            return ("<span style='color:%s'>%s</span><span style='color:%s'>%s</span>"
                    % (C_GRAY, _h.escape(line[:i]), color, _h.escape(line[i:])))
        return _h.escape(line)

    def _append_log(self, line, color=None):
        """日志区: 保留最近 500 行; 按当前过滤级别决定是否立即显示"""
        lv = self._log_level(line)
        self._log_lines.append((line, color, lv))
        if len(self._log_lines) > 500:
            self._log_lines = self._log_lines[-500:]
        if self._log_filter == "all" or self._log_filter == lv:
            self.log_view.append(self._fmt_log(line, color))
            self.log_view.moveCursor(QTextCursor.End)

    def _render_log(self):
        """过滤级别变化时整块重绘"""
        self.log_view.clear()
        want = self._log_filter
        for line, color, lv in self._log_lines:
            if want == "all" or want == lv:
                self.log_view.append(self._fmt_log(line, color))
        self.log_view.moveCursor(QTextCursor.End)

    def _on_log_filter(self, key):
        self._log_filter = key or "all"
        self._render_log()

    # ---------- 状态栏 ----------
    def _build_statusbar(self):
        sb = QStatusBar()
        sb.setSizeGripEnabled(False)
        self.setStatusBar(sb)
        self.lb_stage = QLabel("阶段: 空闲")
        self.lb_disk = QLabel("磁盘 --")
        self.lb_conns = QLabel("连接 0")
        self.lb_net = QLabel("● 待机")
        self.lb_ver = QLabel(BYLINE)
        for lb, color in ((self.lb_stage, None), (self.lb_disk, None),
                          (self.lb_conns, None), (self.lb_net, C_GRAY), (self.lb_ver, C_GRAY)):
            lb.setStyleSheet("padding:0 10px;font-size:11px;" +
                             ("color:%s;" % (color or TXT)))
            sb.addPermanentWidget(lb) if lb == self.lb_ver else sb.addWidget(lb)

    # ---------- 菜单动作 ----------
    def _choose_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择下载目录", self.outdir)
        if d:
            self.outdir = d
            # ★ 必须同步进 self.cfg 并落盘。
            #   旧实现只改 self.outdir —— 于是"用菜单选目录, 然后进设置对话框点保存"
            #   会把目录弹回旧值 (对话框读的是 self.cfg), 用户会以为保存坏了。
            #   两个入口改的是同一个状态, 就必须写同一份数据。
            self.cfg["outdir"] = d
            save_settings(self.cfg)
            self.lb_path.setText(d)
            self._refresh_folder()
            self._append_log("[%s] 下载目录已设为: %s" % (time.strftime("%H:%M:%S"), d))

    def _open_dir(self):
        try:
            os.makedirs(self.outdir, exist_ok=True)
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(self.outdir))):
                raise OSError("系统未能打开目录")
        except Exception as e:
            InfoBar.error("无法打开目录", str(e), duration=3000,
                          position=InfoBarPosition.TOP_RIGHT, parent=self)

    def _open_url(self, url, label=""):
        """
        打开外部链接。

        ★ 旧实现是 `try: webbrowser.open(url) except: pass` —— 三种失败全被吞掉:
          没有默认浏览器、被安全软件拦、webbrowser 返回 False 但没抛异常。
          用户点了菜单什么都没发生, 只能认为"这功能是坏的"。
          现在打不开就把链接【摆在用户面前】并复制到剪贴板, 让他自己粘。
        """
        ok = False
        err = ""
        try:
            if sys.platform.startswith("win"):
                # Windows 上 startfile 走 ShellExecute, 比 webbrowser 可靠
                # (webbrowser 在没有默认浏览器时会静默返回 False)
                os.startfile(url)
                ok = True
            elif sys.platform == "darwin":
                import subprocess
                ok = subprocess.call(["open", url]) == 0
            else:
                import webbrowser
                ok = bool(webbrowser.open(url))
        except Exception as e:
            err = "%s: %s" % (type(e).__name__, e)

        if ok:
            return True
        self._url_fallback(url, label, err)
        return False

    def _url_fallback(self, url, label, err=""):
        """打不开浏览器时的兜底: 把链接显示出来 + 复制到剪贴板。"""
        try:
            QApplication.clipboard().setText(url)
            copied = "（链接已复制到剪贴板）"
        except Exception:
            copied = ""
        body = ("没能打开浏览器%s\n\n"
                "要打开的内容：%s\n\n%s\n%s\n\n"
                "可以手动把上面的链接粘到浏览器里。"
                % (("：%s" % err) if err else "（可能没有设置默认浏览器）",
                   label or "链接", url, copied))
        box = MessageBox("打不开浏览器", body, self)
        box.yesButton.setText("知道了")
        box.cancelButton.hide()
        box.exec()

    def _open_local_doc(self):
        """
        打开本地使用说明。

        ★ 为什么优先本地: 帮助文档应该【离线可用】。
          用户卡住的时候往往正因为网络/下载出问题, 这时候把他甩到网页上是最差的体验。
          本地找不到才退回在线 README。
        """
        for p in self._doc_candidates():
            if os.path.exists(p):
                try:
                    if sys.platform.startswith("win"):
                        os.startfile(p)
                    elif sys.platform == "darwin":
                        import subprocess
                        subprocess.call(["open", p])
                    else:
                        import subprocess
                        subprocess.call(["xdg-open", p])
                    return True
                except Exception:
                    break
        # 本地没有 -> 退到在线
        return self._open_url(README_URL + ANCHOR_USAGE, "在线使用说明")

    def _doc_candidates(self):
        """使用说明可能在哪几个位置 (打包/源码、同级/docs 都试一遍)。"""
        out = []
        names = ("使用说明.txt",)
        bases = []
        if getattr(sys, "frozen", False):
            bases.append(os.path.dirname(sys.executable))
        bases.append(os.path.dirname(os.path.abspath(__file__)))
        bases.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        for b in bases:
            for n in names:
                out.append(os.path.join(b, n))
                out.append(os.path.join(b, "docs", n))
        seen, uniq = set(), []
        for p in out:
            if p not in seen:
                seen.add(p)
                uniq.append(p)
        return uniq

    def _check_update(self):
        """
        检查有没有新版本。

        ★ 网络请求必须放后台线程: 在主线程里发 HTTP 会把界面冻住 ——
          用户在等一个"检查更新"的时候窗口没反应, 会以为程序死了。
          旧版帮助菜单里根本没有这个功能, 只有三个指向占位地址的链接。
        """
        self._append_log("[%s] 正在检查更新…" % time.strftime("%H:%M:%S"), C_GRAY)
        w = self

        class _Upd(QObject):
            done = Signal(dict)

        self._upd = _Upd()
        self._upd.done.connect(self._on_update_result)

        def work():
            info = {"ok": False, "err": "", "latest": "", "url": RELEASES_URL, "notes": ""}
            try:
                import urllib.request
                req = urllib.request.Request(
                    "https://api.github.com/repos/%s/releases/latest" % REPO_SLUG)
                req.add_header("User-Agent", "mirom-update-check")
                req.add_header("Accept", "application/vnd.github+json")
                with urllib.request.urlopen(req, timeout=12) as r:
                    import json as _json
                    d = _json.loads(r.read().decode("utf-8"))
                info["ok"] = True
                info["latest"] = (d.get("tag_name") or "").lstrip("v")
                info["url"] = d.get("html_url") or RELEASES_URL
                info["notes"] = (d.get("body") or "")[:400]
            except Exception as e:
                info["err"] = "%s: %s" % (type(e).__name__, e)
            try:
                w._upd.done.emit(info)
            except Exception:
                pass                      # 窗口已销毁就别再发了

        threading.Thread(target=work, daemon=True, name="mirom-update").start()

    def _on_update_result(self, info):
        ts = time.strftime("%H:%M:%S")
        if not info.get("ok"):
            self._append_log("[%s] 检查更新失败: %s" % (ts, info.get("err", "?")), C_ORANGE)
            box = MessageBox("检查更新失败",
                             "没能连上 GitHub。\n\n%s\n\n"
                             "可以手动到项目主页看看有没有新版本：\n%s"
                             % (info.get("err", ""), RELEASES_URL), self)
            box.yesButton.setText("打开下载页")
            box.cancelButton.setText("关闭")
            if box.exec():
                self._open_url(RELEASES_URL, "下载页")
            return

        cur = ENGINE_VERSION
        latest = info.get("latest") or ""
        self._append_log("[%s] 最新版本: %s (当前 %s)" % (ts, latest or "?", cur), C_GRAY)

        def ver_tuple(s):
            try:
                return tuple(int(x) for x in str(s).split(".")[:4])
            except Exception:
                return (0,)

        if latest and ver_tuple(latest) > ver_tuple(cur):
            box = MessageBox("发现新版本",
                             "当前版本：%s\n最新版本：%s\n\n%s"
                             % (cur, latest, info.get("notes", "")), self)
            box.yesButton.setText("去下载")
            box.cancelButton.setText("以后再说")
            if box.exec():
                self._open_url(info.get("url") or RELEASES_URL, "新版本下载页")
        else:
            box = MessageBox("已是最新版本",
                             "当前版本 %s，已经是最新的了。\n\n"
                             "项目主页：%s" % (cur, REPO_URL), self)
            box.yesButton.setText("打开项目主页")
            box.cancelButton.setText("关闭")
            if box.exec():
                self._open_url(REPO_URL, "项目主页")

    def _open_tune(self):
        p = os.path.join(os.path.expanduser("~"), ".mirom_tune.json")
        if not os.path.exists(p):
            InfoBar.info("暂无缓存", "还没有调优记录", duration=2500,
                         position=InfoBarPosition.TOP_RIGHT, parent=self)
            return
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(p)):
                raise OSError("没有可打开缓存的程序")
        except OSError as exc:
            InfoBar.warning("打开失败", str(exc), duration=3000, parent=self)

    def _clear_tune(self):
        p = os.path.join(os.path.expanduser("~"), ".mirom_tune.json")
        try:
            if os.path.exists(p):
                os.remove(p)
            InfoBar.success("已清空", "下次运行会重新做并发调优", duration=2500,
                            position=InfoBarPosition.TOP_RIGHT, parent=self)
        except Exception as e:
            InfoBar.error("删除失败", str(e), duration=3000,
                          position=InfoBarPosition.TOP_RIGHT, parent=self)

    def _clear_log(self):
        self.log_view.clear()
        self._log_lines = []

    def _run_selftest(self):
        """在日志和对话框中显示自检结果。"""
        from mirom import selftest, SELFTEST_RESULT
        import io
        import contextlib
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                rc = selftest()
        except Exception as e:
            import traceback
            rc = 1
            buf.write("自检异常: %s\n%s\n" % (e, traceback.format_exc()))
        full = buf.getvalue()
        ok = (rc == 0)

        # 日志区保留【完整】输出 —— 失败时要能整段贴出来
        self._append_log("[%s] 引擎自检: %s"
                         % (time.strftime("%H:%M:%S"),
                            "全部通过 ✅" if ok else "有失败项 ❌"),
                         C_GREEN if ok else C_RED)
        for ln in full.splitlines():
            self._append_log("    " + ln)

        # ★ 计数直接读自检给出的结构化结果。
        #   旧实现是 `sum(1 for ln in lines if " PASS " in ln)` —— 拿字符串数数:
        #   检查名或详情里只要出现 "PASS" 字样就会多算, 而且【数不出跳过项】。
        #   打包运行时静态体检有 3 项是跳过的, 旧口径会把它算成"通过了 55 项",
        #   实际只跑了 52 项。现在 skipped 单独一栏。
        r = SELFTEST_RESULT or {}
        total = r.get("total", 0)
        n_pass = r.get("passed", 0)
        n_skip = r.get("skipped", 0)
        n_fail = r.get("failed", 0)
        fails = [str(x) for x in (r.get("fails") or [])]
        skips = r.get("skips") or []

        if ok:
            body = ("引擎自检全部通过 ✅\n\n"
                    "共 %d 项：通过 %d，跳过 %d，失败 0。\n\n"
                    "覆盖范围：URL 解析 / 内嵌 MD5 提取 / 镜像展开 / 磁盘探测 /\n"
                    "写入路径 / 分片算法 / 无控制台兼容 / 取消通道 / 静态体检 / 记账。"
                    % (total, n_pass, n_skip))
            if skips:
                body += ("\n\n因环境限制未执行的项：\n"
                         + "\n".join("· %s —— %s" % (n, w) for n, w in skips[:6]))
        else:
            shown = "\n".join("· " + f[:96] for f in fails[:8]) or "(未能定位到具体失败行)"
            body = ("引擎自检发现问题 ❌\n\n"
                    "共 %d 项：通过 %d，跳过 %d，失败 %d。\n\n%s\n\n"
                    "完整输出已写入运行日志（编辑 → 复制全部日志）。"
                    % (total, n_pass, n_skip, n_fail, shown))

        box = MessageBox("运行引擎自检", body, self)
        box.yesButton.setText("确定")
        box.cancelButton.setText("取消")
        # ⚠ 这里【不要】再 connect cancelButton.clicked ——
        #   MessageBoxBase 已经把它接到自己的 reject() 了, 再加一条会因为
        #   "内置的先连先跑"而让返回值不可预期 (冲突对话框上就是这么栽的)。
        try:
            box.textLayout.addWidget(CaptionLabel("完整输出已写入运行日志"))
        except Exception:
            pass
        box.exec()

    def _export_csv(self):
        """按任务实际执行的阶段导出测量值、时序和事件。"""
        m = self.measure or {}
        has_measure = bool(m.get("probe") or m.get("baseline") or m.get("ramp"))
        has_series = bool(self.chart.ts)
        if not has_measure and not has_series:
            InfoBar.info("暂无数据", "先点「仅测速」或「开始下载」, 有数据后再导出",
                         duration=3500, position=InfoBarPosition.TOP_RIGHT, parent=self)
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出测试数据", "mirom_speed.csv",
                                              "CSV (*.csv)")
        if not path:
            return
        try:
            import csv as _csv
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                wr = _csv.writer(f)

                # ── ① 测量结果 ──
                if has_measure:
                    wr.writerow(["# mirom 测试数据"])
                    wr.writerow(["URL", m.get("url", "")])
                    wr.writerow(["文件名", m.get("file", "")])
                    wr.writerow(["文件大小(字节)", m.get("size", 0)])
                    wr.writerow(["代理", m.get("proxy") or "(无)"])
                    wr.writerow(["限速(MB/s)", m.get("limit_mbps") or 0])
                    c = m.get("chosen") or {}
                    wr.writerow(["最终选择",
                                 "%s @ %s 连接, %s MB/s, CV %s%%"
                                 % (c.get("tag"), c.get("conns"),
                                    c.get("MBps") if c.get("MBps") is not None else "未测",
                                    c.get("cv") if c.get("cv") is not None else "-")])
                    wr.writerow([])

                    wr.writerow(["# ① 节点探测"])
                    wr.writerow(["节点", "主机", "评级", "可用", "大小(字节)",
                                 "TTFB(ms)", "连接建立(ms)", "服务器",
                                 "支持Range", "实测速率(KB/s)", "错误"])
                    for p in m.get("probe") or []:
                        wr.writerow([p.get("tag"), p.get("host"), p.get("quality"),
                                     "是" if p.get("ok") else "否", p.get("size", 0),
                                     p.get("ttfb_ms", ""), p.get("connect_ms", ""), p.get("server", ""),
                                     "是" if p.get("range") else "否",
                                     p.get("stall_kbps", ""), p.get("err") or ""])
                    wr.writerow([])

                    wr.writerow(["# ② 单连接基准测速"])
                    wr.writerow(["节点", "连接数", "平均(MB/s)", "最低", "最高",
                                 "抖动CV(%)", "失败连接", "采样方式"])
                    for p in m.get("baseline") or []:
                        wr.writerow([p.get("tag"), p.get("nconn"), p.get("MBps"),
                                     p.get("min"), p.get("max"), p.get("cv"),
                                     p.get("errors"),
                                     p.get("sample", "基准")])
                    wr.writerow([])

                    wr.writerow(["# ③ 并发爬坡 (找拐点)"])
                    wr.writerow(["节点", "连接数", "平均(MB/s)", "最低", "最高",
                                 "抖动CV(%)", "失败连接"])
                    for p in m.get("ramp") or []:
                        wr.writerow([p.get("tag"), p.get("nconn"), p.get("MBps"),
                                     p.get("min"), p.get("max"), p.get("cv"),
                                     p.get("errors")])
                    wr.writerow([])

                # ── ② 下载时序 ──
                if has_series:
                    tags = sorted(self.chart.per.keys())
                    wr.writerow(["# ④ 下载实时速度 (约每 0.5 秒采样)"])
                    wr.writerow(["已用(秒)", "总速度(MB/s)"]
                                + ["%s(MB/s)" % t for t in tags])
                    for i, t in enumerate(self.chart.ts):
                        row = ["%.1f" % t, "%.2f" % self.chart.tot[i]]
                        for tg in tags:
                            arr = self.chart.per[tg]
                            row.append("%.2f" % arr[i] if i < len(arr) else "")
                        wr.writerow(row)
                    wr.writerow([])

                # ── ③ 事件 ──
                ev = getattr(self.chart, "events", None) or []
                if ev:
                    wr.writerow(["# ⑤ 关键事件"])
                    wr.writerow(["已用(秒)", "事件"])
                    for e in ev:
                        try:
                            wr.writerow(["%.1f" % e[0], e[1]])
                        except Exception:
                            pass
            InfoBar.success("已导出", path, duration=4000,
                            position=InfoBarPosition.TOP_RIGHT, parent=self)
        except Exception as e:
            InfoBar.error("导出失败", str(e), duration=4000,
                          position=InfoBarPosition.TOP_RIGHT, parent=self)

    def _select_all(self):
        """全选链接输入框的内容 (旧版这里挂的是 None —— 菜单项摆在那儿但点了没反应)。"""
        self.ed_url.setFocus()
        self.ed_url.selectAll()

    def _copy_log(self):
        txt = "\n".join(line for line, _, _ in self._log_lines)
        if not txt.strip():
            InfoBar.info("日志为空", "还没有可复制的内容", duration=2000,
                         position=InfoBarPosition.TOP_RIGHT, parent=self)
            return
        QApplication.clipboard().setText(txt)
        InfoBar.success("已复制", "%d 行日志已复制到剪贴板" % len(self._log_lines),
                        duration=2500, position=InfoBarPosition.TOP_RIGHT, parent=self)

    def _open_settings(self):
        dlg = SettingsDialog(self.cfg, self)
        if dlg.exec() != QDialog.Accepted:
            return
        new = dlg.values()
        self.cfg.update(new)
        self.outdir = self.cfg["outdir"]
        self._refresh_folder()
        ok = save_settings(self.cfg)
        # 界面上的"输出"格子要跟着变, 否则用户会以为没生效
        try:
            self.lb_path.setText(self.outdir)
        except Exception:
            pass
        try:
            os.makedirs(self.outdir, exist_ok=True)
        except Exception:
            pass
        if ok:
            InfoBar.success("设置已保存", self._settings_summary(),
                            duration=4000, position=InfoBarPosition.TOP_RIGHT, parent=self)
        else:
            InfoBar.warning("设置仅本次生效", "无法写入 %s, 重启后会丢失" % SETTINGS_PATH,
                            duration=5000, position=InfoBarPosition.TOP_RIGHT, parent=self)

    def _settings_summary(self):
        c = self.cfg
        bits = ["连接 " + ("自动" if not c["conns"] else str(c["conns"])),
                "上限 %d" % c["max_conns"],
                "限速 " + ("关闭" if c["limit_mbps"] <= 0 else "%g MB/s" % c["limit_mbps"])]
        if c["multi"]:
            bits.append("多线路聚合")
        if not c["verify"]:
            bits.append("不校验 MD5")
        if c["retune"]:
            bits.append("每次重调优")
        if c["proxy"]:
            bits.append("代理已启用")
        return " · ".join(bits)

    def _reset_settings(self):
        self.cfg = dict(DEFAULT_SETTINGS, announce_seen=self.cfg.get("announce_seen", ""))
        self.outdir = self.cfg["outdir"]
        self._refresh_folder()
        ok = save_settings(self.cfg)
        self.lb_path.setText(self.outdir)
        if not ok:
            InfoBar.warning("未保存", "默认设置仅本次生效", duration=3000, parent=self)
            return
        InfoBar.success("已重置", "下载设置已恢复默认", duration=2500,
                        position=InfoBarPosition.TOP_RIGHT, parent=self)

    # ---------- 快捷方式 / 开机启动 ----------
    def _exe_path(self):
        """当前可执行文件路径 (冻结后是 exe, 源码运行时是 pythonw/python)。"""
        return os.path.abspath(sys.executable)

    def _shortcut_spec(self):
        """
        算出快捷方式该指向什么、用什么图标。

        ★ 两种运行方式必须分开处理 (实测: 直接拿 sys.executable 会在源码模式下
          生成一个指向 python.exe、又没有脚本参数的快捷方式 —— 双击毫无反应,
          而用户只会觉得"这功能是坏的"):
            冻结成 EXE -> 目标就是 exe 自己, 无参数, 图标取自 exe 内嵌资源
            跑源码     -> 目标用 pythonw.exe (不弹控制台), 参数是本脚本,
                          图标用 assets\\logo.ico
        """
        exe = os.path.abspath(sys.executable)
        if getattr(sys, "frozen", False):
            return exe, "", "%s,0" % exe
        # 源码模式: 优先 pythonw.exe, 免得起一个黑框
        pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
        target = pyw if os.path.exists(pyw) else exe
        script = os.path.abspath(__file__)
        ico = _asset("logo.ico") or target
        return target, '"%s"' % script, ("%s,0" % ico if ico else "")

    def _make_shortcut(self, folder, name):
        """
        在 folder 里建一个指向本程序的快捷方式, 并显式写上图标。

        ★ 为什么必须显式写 IconLocation:
          实测现有那个 .lnk 的 IconLocation 是 ",0" —— 路径是空的, 于是
          Windows 只能显示一个通用图标。快捷方式不会自动去读 exe 的内嵌图标,
          必须写成 "<exe路径>,0" 才稳。
        ★ 为什么走 PowerShell 的 WScript.Shell:
          它是系统自带组件, 不需要 pywin32 (少一个依赖, 打包也小)。
          调用必须隐藏窗口 —— 见 _run_hidden_ps 的注释。
        """
        if not sys.platform.startswith("win"):
            return None, "仅支持 Windows"
        lnk = os.path.join(folder, name + ".lnk")
        target, args, icon = self._shortcut_spec()

        def q(s):
            return s.replace("'", "''")
        ps = ("$w=New-Object -ComObject WScript.Shell;"
              "$s=$w.CreateShortcut('%s');"
              "$s.TargetPath='%s';"
              "%s"
              "$s.WorkingDirectory='%s';"
              "%s"
              "$s.Description='小米 ROM 下载加速器';"
              "$s.Save()"
              % (q(lnk), q(target),
                 ("$s.Arguments='%s';" % q(args)) if args else "",
                 q(os.path.dirname(target)),
                 ("$s.IconLocation='%s';" % q(icon)) if icon else ""))
        try:
            r = _run_hidden_ps(ps)
            if r.returncode != 0:
                return None, (r.stderr or r.stdout or "创建失败").strip()[:140]
            if not os.path.exists(lnk):
                return None, "脚本执行了但快捷方式没生成"
            return lnk, None
        except Exception as e:
            return None, "%s: %s" % (type(e).__name__, e)

    def _startup_dir(self):
        return os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")),
                            "Microsoft", "Windows", "Start Menu", "Programs", "Startup")

    def _autostart_lnk(self):
        return os.path.join(self._startup_dir(), "mirom.lnk")

    def _autostart_on(self):
        return os.path.exists(self._autostart_lnk())

    def _toggle_autostart(self):
        if not sys.platform.startswith("win"):
            InfoBar.warning("不支持", "开机自启仅支持 Windows", duration=2500,
                            position=InfoBarPosition.TOP_RIGHT, parent=self)
            return
        p = self._autostart_lnk()
        if os.path.exists(p):
            try:
                os.remove(p)
            except Exception as e:
                InfoBar.error("关闭失败", str(e), duration=3500,
                              position=InfoBarPosition.TOP_RIGHT, parent=self)
                return
            InfoBar.success("已关闭开机自启", "下次开机不会自动运行 mirom",
                            duration=3000, position=InfoBarPosition.TOP_RIGHT, parent=self)
        else:
            lnk, err = self._make_shortcut(self._startup_dir(), "mirom")
            if err:
                InfoBar.error("创建失败", err, duration=4000,
                              position=InfoBarPosition.TOP_RIGHT, parent=self)
                return
            InfoBar.success("已开启开机自启", "下次开机会自动启动 mirom",
                            duration=3000, position=InfoBarPosition.TOP_RIGHT, parent=self)
        self._refresh_autostart_action()

    def _make_desktop_shortcut(self):
        if not sys.platform.startswith("win"):
            InfoBar.warning("不支持", "创建快捷方式仅支持 Windows", duration=2500,
                            position=InfoBarPosition.TOP_RIGHT, parent=self)
            return
        desk = os.path.join(os.path.expanduser("~"), "Desktop")
        lnk, err = self._make_shortcut(desk, "mirom")
        if err:
            InfoBar.error("创建失败", err, duration=4000,
                          position=InfoBarPosition.TOP_RIGHT, parent=self)
            return
        InfoBar.success("已创建", lnk, duration=4000,
                        position=InfoBarPosition.TOP_RIGHT, parent=self)

    def _refresh_autostart_action(self):
        """把菜单勾选态同步成磁盘上的真实情况。"""
        act = getattr(self, "_act_autostart", None)
        if act is not None:
            try:
                act.setChecked(self._autostart_on())
            except Exception:
                pass

    def _save_diag(self):
        """把诊断报告存到下载目录旁边, 方便小白用户直接发给人看。"""
        import io
        import contextlib
        import platform
        buf = io.StringIO()
        try:
            from mirom import selftest
            with contextlib.redirect_stdout(buf):
                rc = selftest()
        except Exception as e:
            rc = 1
            buf.write("自检异常: %s\n" % e)
        path = os.path.join(self.outdir, "mirom_diag.txt")
        try:
            os.makedirs(self.outdir, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write("mirom 诊断报告\n" + "=" * 50 + "\n")
                f.write("版本      : %s\n" % ENGINE_VERSION)
                f.write("打包方式  : %s\n" % ("PyInstaller EXE"
                                              if getattr(sys, "frozen", False) else "源码运行"))
                f.write("Python    : %s\n" % sys.version.replace("\n", " "))
                f.write("平台      : %s / %s\n" % (sys.platform, platform.platform()))
                f.write("执行文件  : %s\n" % sys.executable)
                f.write("下载目录  : %s\n" % self.outdir)
                settings = dict(self.cfg, proxy="已配置" if self.cfg.get("proxy") else "")
                f.write("设置      : %s\n" % json.dumps(settings, ensure_ascii=False))
                f.write("\n引擎自检  : %s\n" % ("全部通过" if rc == 0 else "有失败项"))
                f.write("-" * 50 + "\n")
                f.write(buf.getvalue())
            InfoBar.success("已生成", path, duration=5000,
                            position=InfoBarPosition.TOP_RIGHT, parent=self)
        except Exception as e:
            InfoBar.error("生成失败", str(e), duration=4000,
                          position=InfoBarPosition.TOP_RIGHT, parent=self)

    def _about_resume(self):
        InfoBar.info("断点续传",
                     "中断后重新点「开始下载」即可自动续传; 断点文件为 <文件名>.mirom.json",
                     duration=6000, position=InfoBarPosition.TOP_RIGHT, parent=self)

    def _about(self):
        from qfluentwidgets import MessageBox
        box = MessageBox("关于 mirom",
                         "小米 ROM 下载加速器  v%s  %s\n\n"
                         "支持小米 ROM 公开直链，实际速度取决于线路和服务器。\n\n"
                         "· 探测节点的分段读取能力，按文件大小和网络情况调整连接数\n"
                         "· 支持断点续传、下载限速、HTTP 代理和同名文件保护\n"
                         "· 可输入完整 MD5，或核对文件名中的 MD5 前缀\n\n"
                         "技术栈: Python 3 · PySide6 · PyQt-Fluent-Widgets · pyqtgraph\n"
                         "开源协议: MIT\n\n"
                         "免责: 仅加速下载小米官方服务器上的公开固件, 不修改、"
                         "不重打包、不绕过授权。刷机有风险, 请自行确认机型与固件匹配。"
                         % (ENGINE_VERSION, BYLINE), self)
        box.yesButton.setText("知道了")
        box.cancelButton.hide()
        # 关于页放上 logo —— 这是用户唯一会主动打开来看的窗口
        try:
            hb = QHBoxLayout()
            lb = QLabel()
            pm = app_icon().pixmap(64, 64)
            if not pm.isNull():
                lb.setPixmap(pm)
                lb.setFixedSize(64, 64)
                lb.setScaledContents(True)
                hb.addWidget(lb)
                hb.addStretch(1)
                box.textLayout.addLayout(hb)
        except Exception:
            pass
        box.exec()


# ═══════════════════════════ 崩溃兜底 ═══════════════════════════
def _writable_dir():
    """
    放崩溃日志的目录。

    ⚠ 不能用 os.path.dirname(__file__): 冻结成 EXE 之后它在 _internal 里面,
      而 _internal 在 Program Files 之类的只读位置时日志写不进去 ——
      偏偏"写不进去"正是最需要日志的时候。优先用 exe 同级目录, 退回用户目录。
    """
    if getattr(sys, "frozen", False):
        d = os.path.dirname(sys.executable)
        try:
            os.makedirs(d, exist_ok=True)
            with tempfile.TemporaryFile(dir=d):
                pass
            return d
        except Exception:
            pass
    else:
        try:
            return os.path.dirname(os.path.abspath(__file__))
        except Exception:
            pass
    return os.path.expanduser("~")


CRASH_LOG = os.path.join(_writable_dir(), "mirom_crash.log")


def install_crash_handler():
    """
    任何未捕获异常都写进 mirom_crash.log 并弹窗提示路径。
    目的: 用户帮忙验证 UI 时, 万一崩了能直接把日志文件发回来, 而不是
    "窗口突然没了" —— 那种反馈没法定位。
    """
    import traceback
    import datetime

    def hook(t, v, tb):
        txt = "".join(traceback.format_exception(t, v, tb))
        try:
            with open(CRASH_LOG, "a", encoding="utf-8") as f:
                f.write("\n=== %s ===\n%s\n" % (datetime.datetime.now(), txt))
        except Exception:
            pass
        # --windowed 打包后 sys.stderr 也是 None, 直接 write 会二次崩溃
        try:
            if sys.stderr is not None:
                sys.stderr.write(txt)
        except Exception:
            pass
        try:
            from qfluentwidgets import MessageBox
            box = MessageBox("mirom 出错了",
                             (txt.strip().splitlines() or ["未知错误"])[-1][:400]
                             + "\n\n完整堆栈已写入:\n" + CRASH_LOG
                             + "\n\n请把该文件反馈给开发者。")
            box.yesButton.setText("知道了")
            box.cancelButton.hide()
            box.exec()
        except Exception:
            pass

    sys.excepthook = hook


# ═══════════════════════════ 启动 ═══════════════════════════
def main():
    args = list(sys.argv[1:])
    shot = None
    desktop = None
    diag = None

    # 打包后也允许在创建窗口前执行诊断。
    if "--version" in args or "-V" in args:
        try:
            sys.stdout.write("mirom %s %s (Python %s)\n"
                             % (ENGINE_VERSION, BYLINE, sys.version.split()[0]))
            sys.stdout.flush()
        except Exception:
            pass
        return 0
    if "--selftest" in args or "--check" in args:
        import io
        import contextlib
        buf = io.StringIO()
        try:
            from mirom import selftest
            with contextlib.redirect_stdout(buf):
                rc = selftest()
        except Exception as e:
            import traceback
            rc = 1
            buf.write("自检异常: %s\n%s\n" % (e, traceback.format_exc()))
        txt = buf.getvalue()
        try:
            sys.stdout.write(txt)
            sys.stdout.flush()
        except Exception:
            pass
        # 没有控制台时 (双击运行 / --windowed) stdout 是 None, 那就落个文件,
        # 免得"跑了但什么都没留下"。
        if sys.stdout is None:
            try:
                p = os.path.join(tempfile.gettempdir(), "mirom_selftest.txt")
                with open(p, "w", encoding="utf-8") as f:
                    f.write(txt)
            except Exception:
                pass
        return rc

    if "--diag" in args:
        i = args.index("--diag")
        diag = args[i + 1] if len(args) > i + 1 else "mirom_diag.txt"
        del args[i:i + 2]
    # --shot-live: 用【真实平台】渲染截图 (窗口藏到 -6000,-6000, 不抢前台)。
    # 必须存在的原因: offscreen 平台的字体库只有 58 个族、缺 微软雅黑,
    # 中文会全变成方框 —— 结构能验, 字体验不了。真实平台有 140 个族。
    live_shot = False
    test_dl = None
    if "--shot-live" in args:
        i = args.index("--shot-live")
        shot = args[i + 1] if len(args) > i + 1 else "shot_live.png"
        live_shot = True
        del args[i:i + 2]
    if "--shot" in args:
        i = args.index("--shot")
        shot = args[i + 1] if len(args) > i + 1 else "shot.png"
        del args[i:i + 2]
    # --test-download <报告文件> <URL> <输出目录> [秒数]
    # 跑一条【真实】下载 (走 GUI 的 _start 路径), 到点自动取消, 然后写报告。
    # 存在的理由: --diag 只证明引擎能 import, --shot 只证明界面能建。
    # PyInstaller 冻结后最经典的坑是 SSL 证书 (certifi 路径丢失) 和线程 ——
    # 这两个只有真的发一次 HTTPS、真的落一次盘才验得出来。
    if "--test-download" in args:
        i = args.index("--test-download")
        seg = args[i + 1:i + 5]
        del args[i:i + 5]
        if len(seg) >= 3:
            try:
                test_dl = (seg[1], seg[2], float(seg[3]) if len(seg) > 3 else 60.0)
            except Exception:
                test_dl = None
            if test_dl:
                test_dl = (seg[0],) + test_dl          # (报告, URL, 目录, 秒)
        else:
            print("用法: --test-download <报告.txt> <URL> <输出目录> [秒数]")
    if "--desktop" in args:
        i = args.index("--desktop")
        try:
            desktop = int(args[i + 1])
        except Exception:
            desktop = None
        del args[i:i + 2]

    # ★ 只要不是"给人看的正常启动", 一律走离屏渲染 —— 一个窗口都不弹。
    #   起因: 自动化测试时 w.show() 会在用户当前桌面上弹出窗口, 实测直接把
    #   正在玩游戏的用户顶掉前台 (SetForegroundWindow 被系统拒绝, 前台仍是游戏)。
    #   offscreen 平台不需要显示器/窗口管理器, 抓图走 w.grab(), 完全无感。
    if shot and not live_shot:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    if test_dl:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"

    # 崩溃兜底要尽早装 —— 放在 QApplication 之后的话,
    # 导入期/初始化期的异常就没人接, EXE 会"窗口一闪就没了"。
    install_crash_handler()

    # ★ AppUserModelID 必须在 QApplication 之前设。
    #   它决定 Windows 任务栏怎么给窗口分组、以及用哪个图标 ——
    #   设晚了任务栏已经用旧 ID 建好分组, 就会一直显示 Python 的图标。
    set_windows_app_id()

    app = QApplication([sys.argv[0]] + args)
    if shot and app.platformName() == "offscreen" and sys.platform == "win32":
        from PySide6.QtGui import QFontDatabase, QFont
        fonts = os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts")
        for filename in ("msyh.ttc", "msyhbd.ttc", "consola.ttf", "segoeui.ttf"):
            QFontDatabase.addApplicationFont(os.path.join(fonts, filename))
        app.setFont(QFont("Microsoft YaHei", 10))
    # 进程级图标: 所有窗口 (含各种 QDialog) 默认继承它, 一个都跑不掉。
    # 任务栏图标也取自这里 (配合上面的 AppUserModelID)。
    try:
        app.setWindowIcon(app_icon())
    except Exception:
        pass
    w = MainWindow()

    # ── 诊断模式: 输出一份环境 + 自检报告, 方便用户反馈问题 ──
    if diag:
        import io, contextlib, platform
        buf = io.StringIO()
        try:
            from mirom import selftest
            with contextlib.redirect_stdout(buf):
                rc = selftest()
        except Exception as e:
            rc = 1
            buf.write("自检异常: %s\n" % e)
        try:
            with open(diag, "w", encoding="utf-8") as f:
                f.write("mirom 诊断报告\n" + "=" * 50 + "\n")
                f.write("版本      : %s\n" % ENGINE_VERSION)
                f.write("打包方式  : %s\n" % ("PyInstaller EXE" if getattr(sys, "frozen", False)
                                              else "源码运行"))
                f.write("Python    : %s\n" % sys.version.replace("\n", " "))
                f.write("平台      : %s / %s\n" % (sys.platform, platform.platform()))
                f.write("执行文件  : %s\n" % sys.executable)
                f.write("下载目录  : %s\n" % w.outdir)
                try:
                    import vdesk
                    f.write("虚拟桌面  : %d 个\n" % vdesk.desktop_count())
                except Exception:
                    f.write("虚拟桌面  : 不可用\n")
                f.write("\n引擎自检  : %s\n" % ("全部通过" if rc == 0 else "有失败项"))
                f.write("-" * 50 + "\n")
                f.write(buf.getvalue())
        except OSError:
            return 1
        return rc

    # ── EXE 端到端下载自测 ──
    if test_dl:
        rep_path, dl_url, dl_dir, dl_secs = test_dl
        ev = {"done": None, "err": None, "prog": None, "meta": None,
              "nprog": 0, "logs": [], "tcancel": None, "t0": time.time()}
        w.sig.prog.connect(lambda d: ev.update(prog=d, nprog=ev["nprog"] + 1,
                                              tprog=time.time()))
        w.sig.meta.connect(lambda d: ev.update(meta=d))
        w.sig.done.connect(lambda r: ev.update(done=r, tdone=time.time()))
        w.sig.err.connect(lambda s: ev.update(err=s))
        w.sig.log.connect(lambda s: ev["logs"].append(
            "[%6.1fs] %s" % (time.time() - ev["t0"], s)))
        try:
            os.makedirs(dl_dir, exist_ok=True)
        except Exception:
            pass
        w.ed_url.setText(dl_url)
        w.outdir = dl_dir
        # 自动化入口在专用测试目录按引擎默认策略处理已有文件。
        w.auto_conflict = ("go", None)
        w._start(probe=False)

        def _do_cancel():
            # 只有"确实还在跑"才算一次取消。若任务早已自然完成, 就不能记 tcancel,
            # 否则 tdone - tcancel 会变成负数 (实测打印出"收尾耗时 -330.4s")。
            if w.eng is not None and w.eng.is_alive():
                ev["tcancel"] = time.time()
                w._cancel()
                ev["alive_at_cancel"] = True
            else:
                ev["finished_early"] = True

        # 到点收工 —— 别让自测把整个 ROM 真下完
        QTimer.singleShot(int(dl_secs * 1000), _do_cancel)

        def _finish():
            # 再等 20s 让 cancel 真正落地 (实测取消约 6s)
            for _ in range(2):
                app.processEvents()
                if ev["done"] is not None or ev["err"] is not None:
                    break
                time.sleep(0.5)

            files = []
            try:
                for nm in sorted(os.listdir(dl_dir)):
                    fp = os.path.join(dl_dir, nm)
                    if os.path.isfile(fp) and not nm.endswith(".json"):
                        files.append((nm, os.path.getsize(fp)))
            except Exception:
                pass
            states = [nm for nm in (os.listdir(dl_dir) if os.path.isdir(dl_dir) else [])
                      if nm.endswith(".json")]
            pr = ev["prog"] or {}
            md = (ev["meta"] or {}).get("mirrors") or []
            en = [m for m in md if m.get("enabled")]

            L = []
            L.append("mirom EXE 端到端下载自测")
            L.append("=" * 52)
            L.append("URL       : %s" % dl_url.split("?")[0].split("#")[0])
            L.append("输出目录  : %s" % dl_dir)
            L.append("运行时长  : %.0f 秒 (到点自动取消)" % dl_secs)
            L.append("")
            L.append("[冻结环境关键能力]")
            L.append("  HTTPS/TLS 握手     : %s"
                     % ("成功 (拿到 %d 个可用节点)" % len(md) if md else "未拿到节点列表 ❌"))
            L.append("  镜像解析           : %s"
                     % ("%d 个, 其中 %d 个启用" % (len(md), len(en)) if md else "失败 ❌"))
            L.append("  后台线程回调       : %s"
                     % ("成功 (收到 %d 个进度包)" % ev["nprog"] if ev["nprog"] else "未收到 ❌"))
            L.append("  日志回调           : %d 条" % len(ev["logs"]))
            L.append("")
            L.append("[下载实测]")
            L.append("  已写入            : %s"
                     % (", ".join("%s (%.1f MB)" % (n, s / 1048576.0) for n, s in files)
                        or "无 ❌"))
            L.append("  进度              : %.2f%%" % pr.get("pct", 0.0))
            L.append("  瞬时/均值/峰值    : %.1f / %.1f / %.1f MB/s"
                     % (pr.get("speed", 0), pr.get("avg", 0), pr.get("peak", 0)))
            L.append("  连接数 (活跃/在途): %d / %d"
                     % (pr.get("conns", 0), pr.get("active", 0)))
            L.append("  续传状态文件      : %s"
                     % (", ".join(states) if states else "无"))
            L.append("")
            L.append("[取消行为]")
            if ev.get("tcancel"):
                L.append("  取消请求发出于     : %.1fs (当时线程存活=%s)"
                         % (ev["tcancel"] - ev["t0"], ev.get("alive_at_cancel")))
                if ev.get("tdone"):
                    L.append("  结束回调到达于     : %.1fs  → 收尾耗时 %.1fs"
                             % (ev["tdone"] - ev["t0"], ev["tdone"] - ev["tcancel"]))
                else:
                    L.append("  结束回调           : ❌ 报告生成时仍未到达 (收尾超 %.0fs)"
                             % (time.time() - ev["tcancel"]))
            else:
                L.append("  任务在取消点之前就已自然完成 (无需取消)")
            L.append("  最后一个进度包于   : %s"
                     % ("%.1fs" % (ev.get("tprog", 0) - ev["t0"]) if ev.get("tprog")
                        else "无"))
            L.append("")
            L.append("[尾部日志]")
            L.extend("  " + s for s in ev["logs"][-25:])
            L.append("")
            L.append("[结果]")
            if ev["err"]:
                L.append("  ❌ 报错: %s" % ev["err"].split("\n")[0][:300])
            elif ev["done"] is not None:
                L.append("  ✅ 正常结束 ok=%s" % ev["done"].get("ok"))
            else:
                L.append("  ⚠ 到点仍未结束")
            # ★ 判定要区分"故意取消"和"失败"。
            #   本测试本来就在 dl_secs 处主动取消, 所以 ok=False 是【预期结果】,
            #   真正要守的是: 结束回调必须到达、且响应要快。
            #   旧实现的病征正是"回调 40 秒后才到", 这条断言就是它的回归门。
            lat = (ev["tdone"] - ev["tcancel"]) if (ev.get("tdone") and ev.get("tcancel")) else None
            early = bool(ev.get("finished_early"))
            c1 = ev.get("tdone") is not None          # 有结束回调
            c2 = ev["err"] is None                    # 没报错
            c3 = lat is not None and lat < 15.0       # 取消响应够快
            if early:
                # 全程跑完了, 那就不该拿"取消够快"当判据, 改判"是否真的下完并通过校验"
                c3 = bool(ev["done"] and ev["done"].get("ok"))
            L.append("")
            L.append("[断言]")
            L.append("  %s 结束回调已到达            %s"
                     % ("✅" if c1 else "❌", "%.1fs" % lat if lat is not None else "—"))
            L.append("  %s 无异常报错" % ("✅" if c2 else "❌"))
            if early:
                L.append("  %s 完整跑完且 ok=True" % ("✅" if c3 else "❌"))
            else:
                L.append("  %s 取消响应 < 15s            %s"
                         % ("✅" if c3 else "❌", "%.1fs" % lat if lat is not None else "n/a"))
            if md:
                L.append("  ✅ TLS/镜像解析成功")
            else:
                L.append("  ℹ️ 本次在探测完成前就取消了, 无节点列表属正常")
            L.append("")
            ok = c1 and c2 and c3
            L.append("  总判定: %s" % ("通过 ✅" if ok else "失败 ❌"))
            try:
                with open(rep_path, "w", encoding="utf-8") as f:
                    f.write("\n".join(L) + "\n")
            except Exception:
                pass
            app.quit()

        QTimer.singleShot(int((dl_secs + 25) * 1000), _finish)
        return app.exec()

    if shot:
        # 截图不展示本地配置中的个人路径。
        w.outdir = r"D:\Downloads\Roms"
        w._refresh_folder()
        w._clear_log()
        w._append_log("mirom " + ENGINE_VERSION + "   ·   截图演示，图表使用模拟数据", C_CYAN)
        w._append_log("粘贴文件直链，确认下载目录后按 Enter 开始。", C_GRAY)
        w.chart.push_demo()
        w.resize(WIN_W, WIN_H)
        if live_shot:
            # 真实窗口 + 藏到屏幕外坐标: 既不抢用户前台, 又能加载系统 CJK 字体。
            w.setWindowFlag(Qt.Tool, True)
            w.move(-6000, -6000)
            w.setAttribute(Qt.WA_DontShowOnScreen, False)
        w.show()                      # offscreen 下的 show 不会产生真实窗口
        app.processEvents()

        def _grab():
            app.processEvents()
            pm = w.grab()
            pm.save(shot)
            print("已保存截图: %s  (%dx%d)  [%s]"
                  % (shot, pm.width(), pm.height(),
                     "真实平台/窗口移出屏外" if live_shot else "离屏渲染, 未弹出任何窗口"))
            app.quit()
        QTimer.singleShot(600 if not live_shot else 1200, _grab)
        return app.exec()

    w.show()

    if desktop and desktop > 1:
        # 未确认绝对桌面编号时不发送全局快捷键，避免影响其他应用。
        QTimer.singleShot(400, lambda: InfoBar.warning(
            "无法自动切换到指定桌面", "请使用系统任务视图移动 mirom 窗口",
            duration=4500, parent=w))

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
