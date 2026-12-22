"""离屏启动真实本地界面，以回环 HTTP 服务检查完整下载流程。"""
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--disable-gpu"
from PySide6.QtWidgets import QApplication
from desktop import Window, downloads_dir, REFERENCES, QDesktopServices
from catalog import INDEX, Catalog
import mirom as M
from presence import record_setup_choice

app = QApplication(["desktop_test"])
payload = bytes(range(256)) * 49152 + b"test-end"
digest = hashlib.md5(payload).hexdigest()
filename = "test-ota_full-OS4.0.6.0.XPCCNXM-user-17.0-" + digest[:10] + ".zip"
page = "/rom/test-china/"
detail = "/download/test-stable-OS4.0.6.0.XPCCNXM/"
urls = ["https://" + name + ".d.miui.com/V1/" + filename for name in ("bigota", "bn", "cdnorg")]
requests = []


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle(self):
        try:
            super().handle()
        except ConnectionResetError:
            pass  # 取消任务时客户端主动结束连接

    def log_message(self, *args):
        pass

    def do_GET(self):
        start, end = map(int, self.headers["Range"].split("=")[1].split("-"))
        tag = self.headers["X-Test"]
        requests.append((tag, start, end))
        if tag == "bigota":
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if tag == "bn" or (tag == "cdnorg" and 'spring-' in self.path):
            time.sleep(0.35)
        self.send_response(206)
        self.send_header("Content-Length", str(end-start+1))
        self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
        self.end_headers()
        try:
            self.wfile.write(payload[start:end+1])
        except OSError:
            pass


def pump(ms=25):
    until = time.monotonic() + ms / 1000
    while time.monotonic() < until:
        app.processEvents()
        time.sleep(0.005)


def js(script):
    response = []
    w.view.page().runJavaScript(script, response.append)
    for _ in range(400):
        pump(10)
        if response:
            return response[0]
    raise AssertionError(script)


def wait(condition, timeout=15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if js("Boolean(" + condition + ")"):
            return
        pump(60)
    raise AssertionError((condition, js("document.body.innerText.slice(-800)")))


def fixture(path, name="", fresh=False):
    if path == INDEX:
        data = [dict(name="测试机型", code="test", regions=[
            dict(page=page, name="国行版"),
            dict(page="/rom/test-taiwan/", name="台湾版 (台版) (TW)"),
        ])]
    elif path == page:
        data = [dict(page=detail, file=filename, version="OS4.0.6.0.XPCCNXM", kind="recovery",
                     date="2026-01-01", android="17", size="12 MB", channel="稳定版")]
    else:
        assert name == filename and path == detail, (path, name)
        data = dict(urls=urls, md5=digest)
    return dict(data=data, time=int(time.time()))


with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as httpd:
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    folder = Path(tmp)
    record_setup_choice(folder, True)
    w = Window(folder)
    reports = []

    def fake_presence(key, run, event):
        reports.append(event)
        return dict(ok=True, name="白熊 1234-567890", ipAvailable=True)

    w.bridge.presence.transport = fake_presence
    w.bridge.seed = {}
    assert w.bridge.prefs["folder"] == downloads_dir()
    w.bridge.prefs.update(folder=tmp, limit=2)
    w.bridge.store.get = fixture
    w.resize(970, 650)
    w.show()

    def connection(mirror, timeout=8, **kwargs):
        conn = http.client.HTTPConnection(*httpd.server_address, timeout=timeout)
        original = conn.request

        def request(method, path, headers):
            return original(method, path, headers=dict(headers, **{"X-Test": mirror["tag"]}))
        conn.request = request
        conn.connect()
        return conn

    try:
        with patch.object(M, "http_connect", connection), patch.object(M, "detect_disk",
                                                                       return_value=("ssd", "SSD")):
            wait("document.body.dataset.ready==='yes'")
            wait("$('presenceToggle').checked && $('presenceState').textContent.includes('已同步')")
            assert js("!document.querySelector('dialog[open]') && !$('brandGuide').hidden")
            assert reports == ["online"]
            print("PASS 按安装页选择自动同步，没有启动弹窗，保留品牌引导")
            version = M.VERSION + (f" Beta {M.BETA_NUMBER}" if M.BETA_NUMBER else "")
            assert w.windowTitle() == f"白熊下载器  {version}  ·  作者QQ:2170209550(周六、日上线)"
            assert w.windowHandle().title() == w.windowTitle()
            print("PASS 桌面窗口标题包含版本号、作者 QQ 和周末上线时间")
            wait("document.fonts.size===3 && Array.from(document.fonts).every(f=>f.status==='loaded')")
            assert js("document.querySelector('.brand b').textContent==='小米' && !document.querySelector('[src=\"/logo.png\"]') && "
                      "document.querySelector('.brand img').naturalWidth===128")
            assert js("getComputedStyle(document.querySelector('.get')).fontFamily.includes('Inter Frozen Medium')")
            assert js("getComputedStyle(document.querySelector('.model')).fontFamily.includes('Source Han Sans CN Medium')")
            assert js("""['#stars','#fav'].every(id=>{
              const center=e=>{const b=e.getBoundingClientRect();return b.top+b.height/2}
              const el=document.querySelector(id)
              return Math.abs(center(el.querySelector('svg'))-center(id==='#fav'?$('name'):el))<1
            })""")
            print("PASS 两套正文字体和国旗字体均加载，机型、下载按钮字体与小米导航图标有效")
            assert js("""(() => {
              const [cn,tw]=$('region').options
              return cn.value==='/rom/test-china/' && tw.value==='/rom/test-taiwan/' &&
                     cn.textContent.trim()==='🇨🇳  中国（国行）' &&
                     tw.textContent.trim()==='🇨🇳  中国台湾' &&
                     ['TW','tw','台湾','中国台湾'].every(s=>regionText(s)===tw.textContent) &&
                     regionText('日本版')==='🇯🇵  日本'
            })()""")
            print("PASS 中国台湾与国行均显示五星红旗，固件目录地址保持独立，其他地区旗帜不变")
            assert js("location.hostname") == "127.0.0.1"
            assert js("performance.getEntriesByType('resource').every(x=>x.name.startsWith(location.origin+'/'))")
            assert js("document.querySelectorAll('.route').length") == 3
            w.resize(900, 570)
            js("document.querySelector('nav [data-tab=settings]').click()")
            wait("!$('settings').hidden && $('contactQQ').textContent==='2170209550'")
            js("$('presenceToggle').click()")
            wait("$('presenceState').textContent.includes('已移除')")
            assert reports == ["online", "erase"]
            reports.clear()
            wait("!$('presenceToggle').disabled && !$('presenceToggle').checked")
            js("$('presenceInfo').click()")
            wait("$('presenceDialog').open && $('presenceAgree').hidden")
            js("$('presenceBack').click();$('presenceToggle').click()")
            wait("$('presenceDialog').open && !$('presenceAgree').hidden && !$('presenceToggle').checked")
            assert js("$('presenceDialog').scrollWidth===$('presenceDialog').clientWidth")
            js("$('presenceBack').click()")
            assert not reports and json.loads((folder / "presence.json").read_text()) == {"enabled": False}
            js("$('presenceToggle').click();$('presenceAgree').click()")
            wait("$('presenceToggle').checked && $('presenceState').textContent.includes('白熊 1234-567890')")
            assert reports == ["online"] and (folder / "presence.json").is_file()
            js("$('presenceToggle').click()")
            wait("!$('presenceToggle').checked && $('presenceState').textContent.includes('已移除')")
            assert reports == ["online","erase"] and json.loads((folder / "presence.json").read_text()) == {"enabled": False}
            print("PASS 关闭时清除凭据并请求删除，查看或取消不报到，主动重开后显示编号")
            assert js("$('aboutVer').textContent") == f"v{version}"
            assert js("$('contact').innerText.includes('侵权联系') && !$('contact').innerText.includes('电话')")
            js("$('references').querySelector('summary').click()")
            wait("$('references').open && $('settings').scrollWidth===$('settings').clientWidth")
            links = [url for sites in REFERENCES.values() for url in sites.values()]
            assert js("all('#siteList button').length") == len(links) >= 11
            with patch.object(QDesktopServices, "openUrl", return_value=True) as opened:
                js("all('#siteList button').forEach(b=>b.click())")
                pump(350)
                assert [c.args[0].toString() for c in opened.call_args_list] == links
                js("send('reference',{group:'其他',site:'https://example.org/'})")
                wait("$('toast').textContent==='无法打开引用站点'")
                assert opened.call_count == len(links)
            with patch.object(QApplication, "clipboard") as clipboard:
                js("$('copyQQ').click()")
                wait("$('toast').textContent==='已复制作者 QQ 号'")
                clipboard.return_value.setText.assert_called_once_with("2170209550")
            assert js("performance.getEntriesByType('resource').every(x=>x.name.startsWith(location.origin+'/'))")
            print("PASS 最小窗口显示免责声明、引用站点与侵权联系，只能打开列出的来源，复制仅含 QQ")
            w.resize(970, 650)
            js("document.querySelector('nav [data-tab=donate]').click()")
            wait("!$('donate').hidden && all('.pay-window img').every(i=>i.naturalWidth>0)")
            assert js("all('.pay-label').map(e=>e.innerText).join('|')==='支付宝|微信'")
            assert js("all('.pay-frame').map(e=>e.getBoundingClientRect().top).every((y,_,ys)=>y===ys[0])")
            for method, width, height in (("alipay", 1200, 1800), ("wechat", 1152, 1152)):
                js(f"document.querySelector('[data-pay={method}]').click()")
                wait(f"$('payDialog').open && $('payImage').naturalWidth==={width} && $('payImage').naturalHeight==={height}")
                js("$('payClose').click()")
            js("document.querySelector('nav [data-tab=library]').click()")
            print("PASS 捐赠菜单、支付宝与微信标签、等高对齐、两张原图预览与关闭")
            js("$('query').value='test';$('query').oninput();$('fav').click()")
            wait("prefs.favorites.includes('test')")
            js("document.querySelector('[data-kind=fastboot]').click()")
            assert js("document.querySelectorAll('.record').length") == 0
            js("document.querySelector('[data-kind=all]').click();document.querySelector('.get').click()")
            wait("$('downloads').classList.contains('floating') && task.winner==='cdnorg'")
            wait("task.points.length>1")
            assert js("task.speed.length===3 && task.speed.some(v=>!v.ok)")
            assert js("$('chart').width>200 && $('nowSpeed').innerText.includes('MB/s')")
            assert js("$('limitBadge').textContent.includes('2 MB/s')")
            assert js("$('limiter').disabled && $('limit').disabled && $('folder').disabled")
            js("$('pause').click()")
            wait("task.paused")
            js("$('collapse').click();$('mini').click();$('pause').click()")
            wait("!task.paused")
            js("$('cancel').click()")
            wait("task.done")
            assert Path(M.state_path(str(folder / filename))).exists()
            js("$('retry').click()")
            wait("!task.done && task.winner==='cdnorg'")
            js("$('collapse').click()")
            wait("task.done", 22)
            assert (folder / filename).read_bytes() == payload
            assert js("$('outcome').textContent") == "完整 MD5 一致"
            saved = json.loads((folder/"downloads.json").read_text(encoding="utf8"))[0]["progress"]
            assert saved["windowSeconds"] == 3 and saved["peak"] > 0
            assert js("$('peakLabel').textContent==='3 秒峰值'")
            assert abs(js("task.peak") - saved["peak"]) < .001
            assert abs(float(js("$('peakSpeed').firstChild.nodeValue"))-saved["peak"]) <= .006
            print("PASS 详情页与持久化记录共用 3 秒滚动峰值")
            assert not (folder / (filename + ".lock")).exists()
            assert not Path(M.state_path(str(folder / filename))).exists()
            # 限速 2 MB/s 时两条可用线路各贡献一个 0.4 MB 左右的真实分片。
            assert any(tag == "bn" and b-a > 1 for tag, a, b in requests)
            assert all(tag == "cdnorg" for tag, a, b in requests if b-a+1 >= M.MB)
            assert js("$('reuse').textContent.includes('已计入下载')")
            assert js("document.querySelectorAll('.result').length") == 3
            js("showTab('settings'); $('limit').value='0.25';$('saveLimit').click()")
            wait("prefs.limit===0.25")
            data = json.loads((folder / "preferences.json").read_text(encoding="utf8"))
            assert data["limit"] == .25 and "proxy" not in data
            from desktop import load_preferences
            assert load_preferences(folder / "preferences.json")["limit"] == .25
            js("$('limit').value='0';$('saveLimit').click()")
            pump(100)
            assert js("prefs.limit===0.25")
            js("$('limiter').click()")
            wait("prefs.limit===0")
            assert load_preferences(folder / "preferences.json")["limit"] == 0
            # 已打开的窗口收到真实定时器信号，读入含新机型的 HTML。
            second_update = False

            def updated(path, old):
                if path == INDEX:
                    extra = '<a href="/rom/spring-eu/">欧洲版</a>' if second_update else ""
                    return (('<dt><a href="/series/test/">测试机型</a></dt>'
                             '<dd><a href="/rom/test-china/">国行版</a></dd>'
                             '<dt><a href="/series/spring/">新增机型 (spring)</a></dt>'
                             '<dd><a href="/rom/spring-cn/">国行版</a>'
                             '<a href="/rom/spring-global/">国际版</a>' + extra + '</dd>'), {})
                if path.startswith("/rom/"):
                    name = filename.replace("test-", "spring-") if "spring" in path else filename
                    table = ('<table><tr><td>a</td><td>b</td><td>c</td><td>OS4.0.6.0.XPCCNXM</td>'
                             '<td>17</td><td>12 MB</td><td>2026-01-01</td></tr></table>'
                             f'<p>{name}<a href="{detail}">下载</a></p>')
                    if second_update and path.endswith("-global/"):
                        table += table.replace("4.0.6.0", "4.0.7.0").replace("01-01", "01-02")
                    return table, {}
                assert path == detail
                return "".join(f'<a href="{u}">线路</a><a href="{u.replace("test-", "spring-")}">新线路</a>'
                               for u in (urls + [urls[0].replace('bigota.', 'extra.')] if second_update else urls)), {}

            js("showTab('library');$('query').value='spring';$('query').oninput()")
            assert js("document.querySelectorAll('.model').length===0")
            assert w.bridge.timer.isActive() and w.bridge.timer.interval() == 1800000
            w.bridge.store = Catalog(folder / "auto", updated)
            w.bridge.timer.setSingleShot(True)
            w.bridge.timer.start(100)
            wait("document.querySelector('.model')?.dataset.code==='spring'")
            assert js("current.code==='test' && document.querySelector('.model .fresh').textContent==='新'")
            js("document.querySelector('.model').click()")
            wait("current.code==='spring' && $('region').options.length===2 && "
                 "expanded.startsWith('spring-') && document.querySelectorAll('.route').length===3")
            js("$('region').selectedIndex=1;$('region').onchange()")
            wait("page==='/rom/spring-global/' && rows.length===1 && document.querySelectorAll('.route').length===3")
            print("PASS 运行中自动发现并搜索到新增机型、保留原选择、生成两个地区、版本和三条下载线路")
            second_update = True
            w.bridge.timer.start(100)
            wait("document.querySelectorAll('.record').length===2 && document.querySelectorAll('.route').length===4")
            assert js("document.querySelector('.details .fresh').textContent==='新' && "
                      "document.querySelector('.route .fresh').textContent==='新' && "
                      "$('region').options.length===3 && $('region').innerText.includes('欧洲版 · 新增') && "
                      "$('region').value==='/rom/spring-global/' && "
                      "document.querySelectorAll('.get').length===2")
            js("$('region').value='/rom/spring-eu/';$('region').onchange()")
            wait("page==='/rom/spring-eu/' && rows.length===1 && document.querySelectorAll('.route').length===4")
            js("document.querySelector('.get').click()")
            wait("task.row.file.startsWith('spring-') && task.winner==='extra'")
            wait("task.done", 18)
            assert js("document.querySelectorAll('.result').length===4 && document.querySelector('.result.good').innerText.includes('extra')")
            assert (folder / filename.replace("test-", "spring-")).read_bytes() == payload
            assert js("$('limitBadge').hidden && !$('limiter').disabled")
            print("PASS 下载期间锁定设置，保存限速、拒绝无效值、重载配置及关闭限速")
            print("PASS 新增线路实际参与测速、成为最优线路并完成文件传输")
            print("PASS 无需重启，界面增加第三地区、第二个包及下载按钮、第四条线路，新增标记可见且地区可切换")
            assert js("$('connections').textContent==='0 / 0' && task.choice.seq>=1")
            js("""showTab('downloads');openDetail(task.id)
            document.querySelector('[data-window="0"]').click()
            for(const [tag,reason,seq,elapsed,conns] of [['cdnorg','slow',100,1,8],['bn','failure',101,3,8],
                                                        ['bn','trial',102,5,16],['bn','trial',102,5,16]]){
              message(JSON.stringify({type:'speed',rows:task.speed,winner:{tag,reason,seq,elapsed,conns}}))
            }
            const plotWidth=$('chart').getBoundingClientRect().width
            pointer=48+3/Math.max(10,task.points.at(-1)[0])*(plotWidth-67)
            draw()""")
            assert js("!$('switchKey').hidden && !$('adjustKey').hidden && task.events.at(-1).label==='8 → 16' && "
                      "task.events.at(-2).at===3 && !$('hover').hidden && $('hover').textContent.includes('请求失败')")
            js("pointer=null;draw()")
            print("PASS 曲线标记换线与调节连接的时间和原因，合并重复通知，完成后活跃与目标均归零")
            print("PASS 本机页面、搜索、收藏、筛选、三线测速、自动下载、图表、暂停、取消、续传、校验、设置")
    finally:
        w.close()
        pump(100)
        httpd.shutdown()
