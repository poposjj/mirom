# -*- coding: utf-8 -*-
"""离屏测试按钮、快捷键和下载引擎，全部文件使用临时目录。"""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
# ★ 测试住在 tests\ 子目录, 程序在上一级。两条都插进去:
#   ROOT 用来找测试自己的资源, 上一级才是 import mirom 的地方。
sys.path.insert(0, os.path.dirname(ROOT))
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Qt, QTimer, QEventLoop
from PySide6.QtWidgets import QApplication, QMenu
from PySide6.QtTest import QTest
import mirom_gui as G
import mirom as M
from test_download import LocalConnection

temp = tempfile.TemporaryDirectory()
OUT = temp.name
G.SETTINGS_PATH = os.path.join(OUT, "settings.json")
M.TUNE_CACHE = os.path.join(OUT, "tune.json")
fixture = SimpleNamespace(payload=b"R" * (8 * M.UNIT), requests=[])
digest = hashlib.md5(fixture.payload).hexdigest()
NAME = f"dijun-ota_full-OS3.0.304.0.WODCNXM-user-16.0-{digest[:10]}.zip"
URL = "https://bigota.d.miui.com/OS3.0.304.0.WODCNXM/" + NAME
target = Path(OUT, NAME)
state = Path(M.state_path(str(target)))
lock = Path(str(target) + ".lock")
patch("socket.create_connection", side_effect=AssertionError("禁止联网")).start()
patch("socket.gethostbyname", side_effect=AssertionError("禁止联网")).start()
patch.object(M, "http_connect", side_effect=lambda *a, **k: LocalConnection(fixture)).start()
patch.object(M, "detect_disk", return_value=("ssd", "SSD")).start()


class _NoConflictDlg(object):
    """替身: 直接按"跳过"返回, 绝不 exec()。"""
    def __init__(self, *a, **k):
        self.result_code = G.CONFLICT_SKIP

    def exec(self):
        return self.result_code


G.ConflictDialog = _NoConflictDlg

# ⚠ ③ MessageBox 是【阻塞模态】, 自动化里没人去点它 —— 一旦有代码路径弹出来,
#    测试就永远停在 exec() 上直到超时 (实测: 给「运行引擎自检」加了结果弹窗之后,
#    整个套件就卡在 A11 不动了)。
#    所以全程把 exec 打桩, 并顺手把弹窗内容记下来供断言使用。
import qfluentwidgets as _qf

DLG = {"n": 0, "title": "", "body": ""}
_orig_mb_exec = _qf.MessageBox.exec


def _auto_exec(self):
    DLG["n"] += 1
    try:
        DLG["title"] = self.titleLabel.text()
    except Exception:
        DLG["title"] = ""
    try:
        DLG["body"] = self.contentLabel.text()
    except Exception:
        DLG["body"] = ""
    return 0


_qf.MessageBox.exec = _auto_exec

RESULTS = []


def chk(name, cond, extra=""):
    RESULTS.append((name, bool(cond), extra))
    print("  %-46s %s %s" % (name, "PASS" if cond else "FAIL", str(extra)[:60]))


def pump(ms=120):
    """跑一段事件循环, 让 InfoBar/动画/信号都处理完"""
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def find_action(win, text):
    for m in win.menuBar().findChildren(QMenu):
        for a in m.actions():
            if a.text().replace("&", "") == text:
                return a
    return None


app = QApplication(["test"])
w = G.MainWindow()
w.outdir = OUT
w.cfg.update(outdir=OUT, conns=1, limit_mbps=1.5)
w.resize(1280, 860)
w.setWindowFlag(Qt.Tool, True)
w.move(-6000, -6000)
w.show()
pump(300)

print("=" * 70)
print("A 阶段: 纯界面交互")
print("=" * 70)

# ── A1 从剪贴板粘贴 ──
app.clipboard().setText(URL)
before = w.ed_url.text()
w.ed_url.setText("")
w.btn_paste.click()
pump()
chk("A1 从剪贴板粘贴按钮", w.ed_url.text() == URL, w.ed_url.text()[-40:])

# ── A2 空链接点开始下载 -> 应拒绝启动 ──
w.ed_url.setText("")
w.btn_go.click()
pump()
chk("A2 空链接不启动引擎", w.eng is None, "eng=%s" % (w.eng is not None))
chk("A2 开始按钮仍可点", w.btn_go.isEnabled())

# ── A3 暂停按钮初始应为禁用 ──
chk("A3 空闲时暂停按钮禁用", not w.btn_pause.isEnabled())
chk("A3 空闲时取消按钮禁用", not w.btn_cancel.isEnabled())

# ── A4 图表冻结按钮 ──
w.chart.push_demo()
pump()
f0 = w.chart.frozen
w.chart.btn_freeze.click(); pump(60)
f1 = w.chart.frozen
w.chart.btn_freeze.click(); pump(60)
f2 = w.chart.frozen
chk("A4 冻结按钮可切换", (not f0) and f1 and (not f2), "%s->%s->%s" % (f0, f1, f2))

# ── A5 时间窗口切换 ──
ok_win = True
for k, exp in (("30", 30), ("120", 120), ("all", None), ("60", 60)):
    w.chart.seg.setCurrentItem(k)
    pump(60)
    if w.chart.window_sec != exp:
        ok_win = False
chk("A5 时间窗口 30/60/120/全程", ok_win, "当前=%s" % w.chart.window_sec)

# ── A6 图例点击开关曲线 ──
ok_leg = True
for tag in ("__total__", "cdnorg", "aliyun", "bn", "__avg__"):
    ent = w.chart._legend.get(tag)
    if not ent:
        ok_leg = False; break
    s0 = ent[1]
    w.chart._toggle_series(tag); pump(40)
    s1 = w.chart._legend[tag][1]
    w.chart._toggle_series(tag); pump(40)
    s2 = w.chart._legend[tag][1]
    if not (s0 and not s1 and s2):
        ok_leg = False
chk("A6 图例 5 项均可开关", ok_leg)

# ── A7 曲线实际隐藏了吗 ──
w.chart._toggle_series("__total__"); pump(60)
vis_off = not w.chart.curve_total.isVisible()
w.chart._toggle_series("__total__"); pump(60)
vis_on = w.chart.curve_total.isVisible()
chk("A7 总速度曲线真的隐藏/恢复", vis_off and vis_on)

# ── A8 日志过滤切换 ──
ok_seg = True
for k in ("warn", "err", "all"):
    w.seg_log.setCurrentItem(k); pump(80)
    if w._log_filter != k:
        ok_seg = False
chk("A8 日志过滤 全部/警告/错误", ok_seg, "当前=%s" % w._log_filter)

# ── A8b 过滤是否真的影响显示内容 ──
w._append_log("[00:00:01] 普通信息行", None)
w._append_log("[00:00:02] ⚠ 警告行", G.C_ORANGE)
w._append_log("[00:00:03] ❌ 错误行", G.C_RED)
w.seg_log.setCurrentItem("err"); pump(80)
txt_err = w.log_view.toPlainText()
w.seg_log.setCurrentItem("warn"); pump(80)
txt_warn = w.log_view.toPlainText()
w.seg_log.setCurrentItem("all"); pump(80)
txt_all = w.log_view.toPlainText()
chk("A8b 仅错误: 只剩错误行",
    ("错误行" in txt_err) and ("警告行" not in txt_err) and ("普通信息行" not in txt_err))
chk("A8c 仅警告: 只显示警告行",
    ("警告行" in txt_warn) and ("普通信息行" not in txt_warn) and ("错误行" not in txt_warn),
    repr(txt_warn[:40]))
chk("A8d 全部: 三行俱在",
    all(s in txt_all for s in ("普通信息行", "警告行", "错误行")))

# ── A9 菜单: 复制链接 ──
w.ed_url.setText(URL)
app.clipboard().setText("")
a = find_action(w, "复制链接")
if a:
    a.trigger(); pump()
chk("A9 菜单-复制链接", app.clipboard().text() == URL, app.clipboard().text()[-30:])
chk("A9 菜单项存在", a is not None)

# ── A10 菜单: 清空日志 ──
n0 = len(w._log_lines)
a = find_action(w, "清空日志")
if a:
    a.trigger(); pump()
chk("A10 菜单-清空日志", len(w._log_lines) == 0 and n0 > 0, "%d -> %d" % (n0, len(w._log_lines)))

# ── A11 菜单: 运行自检 ──
# ── A11 菜单: 运行引擎自检 (必须同时写日志 + 弹结果窗) ──
DLG["n"] = 0
a = find_action(w, "运行引擎自检")
if a:
    a.trigger(); pump(600)
chk("A11 菜单-运行引擎自检", any("自检" in x[0] for x in w._log_lines),
    [x[0] for x in w._log_lines][:1])
# 用户明确要求: "自检不要全靠日志输出, 同时要添加自检后的结果弹窗"
chk("A11b 自检后弹出了结果窗口", DLG["n"] >= 1, "弹窗 %d 个" % DLG["n"])
chk("A11c 弹窗含结论", ("通过" in DLG["body"]) or ("失败" in DLG["body"]),
    DLG["body"][:36].replace("\n", " "))
# 日志必须保留逐项结果 (旧实现只留最后 6 行)
_joined = "\n".join(x[0] for x in w._log_lines)
chk("A11d 日志保留逐项 PASS", _joined.count("PASS") > 20,
    "%d 处 PASS" % _joined.count("PASS"))

# ── A12 菜单: 断点续传说明 (InfoBar) ──
a = find_action(w, "断点续传说明")
if a:
    a.trigger(); pump(200)
chk("A12 菜单-断点续传说明", a is not None and a.isEnabled())

# ── A13 菜单: 关于 (exec 已在文件开头全局打桩, 这里直接断言) ──
DLG["n"] = 0
a = find_action(w, "关于 mirom")
ok_about = False
if a:
    a.trigger()
    pump(300)
    ok_about = DLG["n"] >= 1 and len(DLG["body"]) > 100
chk("A13 菜单-关于弹窗 (含免责声明)", ok_about,
    "标题=%s 正文%d字" % (DLG["title"], len(DLG["body"])))


# ── A14 菜单项清点 ──
allacts = []
for m in w.menuBar().findChildren(QMenu):
    for a in m.actions():
        if a.text():
            allacts.append(a.text().replace("&", ""))
chk("A14 菜单项总数 >= 20", len(allacts) >= 20, "%d 项" % len(allacts))

# ── A15 徽章刷新 ──
w.set_mirrors([{"tag": "cdnorg", "quality": "✓", "note": "", "enabled": True},
               {"tag": "aliyun", "quality": "△", "note": "", "enabled": True},
               {"tag": "bn", "quality": "⚠", "note": "", "enabled": True},
               {"tag": "bigota", "quality": "✗", "note": "", "enabled": False},
               {"tag": "hugeota", "quality": "✗", "note": "", "enabled": False}], picked="cdnorg")
pump()
chk("A15 镜像徽章刷新 (5徽章+1提示)", w.badge_box.count() >= 6, "%d 控件" % w.badge_box.count())

badges = w.findChildren(G.MirrorBadge)
chk("A15b 仅按实测状态显示节点", sum("已选" in b.text() for b in badges) == 1 and
    all("假206" not in b.text() for b in badges))
w.chart.btn_freeze.click()
old_text = w.chart.lab_live.text()
for tick in range(240, 750):
    w.chart.push(dict(elapsed=tick / 2, speed=42, lines={"test": 42}))
chk("A15c 冻结显示仍记录采样", len(w.chart.ts) == 750 and w.chart.lab_live.text() == old_text)
w.chart.btn_freeze.click()
w.chart.seg.setCurrentItem("all")
pump()
chk("A15d 解冻立即刷新，全程保留最早采样", w.chart.lab_live.text().startswith("42.0")
    and w.chart.curve_total.getData()[0][0] == 0)
csv_path = Path(OUT, "speed.csv")
with patch.object(G.QFileDialog, "getSaveFileName", return_value=(str(csv_path), "")):
    w.btn_export.click()
chk("A16 点击按钮导出曲线数据", csv_path.exists() and "总速度(MB/s)" in csv_path.read_text(encoding="utf-8-sig"))
w._append_log("全部日志内容", None)
w.seg_log.setCurrentItem("err")
w.btn_copy_log.click()
chk("A17 日志过滤后仍可复制全部", "全部日志内容" in app.clipboard().text())
w.seg_log.setCurrentItem("all")
with patch.object(G.QFileDialog, "getExistingDirectory", return_value=OUT) as choose:
    w.btn_folder.click()
    chk("A18 更改目录同步至设置", choose.call_count == 1 and G.load_settings()["outdir"] == OUT)
with patch("PySide6.QtGui.QDesktopServices.openUrl", return_value=True) as opened:
    w.activateWindow()
    w.ed_url.setFocus()
    pump()
    QTest.keyClick(w.ed_url, Qt.Key_O, Qt.ControlModifier)
    pump()
    chk("A19 Ctrl+O 只打开一次目录", opened.call_count == 1, opened.call_count)
    w.btn_open.click()
    chk("A20 打开目录按钮", opened.call_count == 2)
w.ed_md5.setText("xyz")
w.btn_go.click()
chk("A21 错误的 MD5 阻止下载", w.eng is None)
w.ed_url.clear()
chk("A22 切换链接清空 MD5", not w.ed_md5.text())
w.ed_url.setText(URL)
w.ed_md5.setText(digest.upper())
w.resize(920, 640)
pump()
chk("A23 小窗口可用", w.width() == 920 and w.height() == 640 and w.folder.width() > 45,
    (w.width(), w.height(), w.folder.width()))


def until(condition, timeout=12):
    end = time.monotonic() + timeout
    while not condition() and time.monotonic() < end:
        pump(50)
    return condition()


print("B 阶段：离线模拟 Range 响应，执行真实下载引擎")
QTest.keyClick(w.ed_url, Qt.Key_F5)
pump()
chk("B1 F5 启动下载", w.eng and not w.btn_go.isEnabled() and not w.btn_settings.isEnabled())
chk("B2 下载阶段可暂停", until(w.btn_pause.isEnabled), w.lb_stage.text())
pump(1050)
QTest.keyClick(w.ed_url, Qt.Key_F6)
pump()
chk("B3 F6 暂停，菜单按钮同步", w.eng and w.eng.is_paused() and
    w.btn_pause.text() == w._commands["pause"].text() == "继续")
w.btn_pause.click()
pump()
chk("B4 按钮继续", w.eng and not w.eng.is_paused() and w.btn_pause.text() == "暂停")
w.btn_cancel.click()
chk("B5 取消后等待收尾", not w.btn_cancel.isEnabled() and not w.btn_go.isEnabled())
chk("B6 断点已保存，文件锁已释放", until(w.btn_go.isEnabled) and state.exists() and not lock.exists(),
    w.lb_stage.text())
w.cfg.update(limit_mbps=0)
w.btn_go.click()
chk("B7 续传后逐字节相同", until(w.btn_go.isEnabled) and target.exists() and
    target.read_bytes() == fixture.payload and not state.exists() and not lock.exists(), w.lb_stage.text())
chk("B8 完整校验", w.lb_md5_state.text() == "完整 MD5 已校验", w.lb_md5_state.text())
chk("B9 软件版本与 ROM 版本各自显示", w.lb_ver.text() == G.BYLINE and
    "OS3" in w.lb_rom_ver.text(), w.lb_rom_ver.text())
chk("B10 小窗口任务信息可见", w.info_card.isVisible() and w.width() == 920 and w.height() == 640,
    (w.width(), w.height()))
target.write_bytes(b"existing")
n_req = len(fixture.requests)
w.btn_go.click()
chk("B11 只校验不能覆盖旧文件", until(w.btn_go.isEnabled) and target.read_bytes() == b"existing"
    and len(fixture.requests) == n_req and w.lb_stage.text() == "校验失败", w.lb_stage.text())
w.resize(1280, 860)
w.btn_probe.click()
chk("B12 仅测速不能暂停", not w.btn_pause.isEnabled() and not w._commands["pause"].isEnabled())
chk("B13 测速没有伪造校验结果", until(w.btn_go.isEnabled) and
    w.lb_md5_state.text() == "仅测速" and "不写入" in w.lb_path.text() and w.lb_stage.text() == "测速完成", w.lb_stage.text())
chk("B14 测速不创建断点或下载文件", not state.exists() and not lock.exists()
    and target.read_bytes() == b"existing")
chk("B15 大窗口尺寸正常", w.width() == 1280 and w.height() == 860)
if any(not ok for _, ok, _ in RESULTS):
    print([x[0] for x in w._log_lines][-12:])
w.close()
pump(150)
patch.stopall()
temp.cleanup()

print()
print("=" * 70)
npass = sum(1 for _, ok, _ in RESULTS if ok)
nfail = len(RESULTS) - npass
print("总计 %d 项:  PASS %d   FAIL %d" % (len(RESULTS), npass, nfail))
if nfail:
    print("失败项:")
    for n, ok, e in RESULTS:
        if not ok:
            print("   ❌ %s  %s" % (n, e))
print("结果: %s" % ("全部通过 ✅" if nfail == 0 else "有失败 ❌"))
print("=" * 70)
app.quit()
sys.exit(int(bool(nfail)))
