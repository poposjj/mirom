"""冻结程序的早期启动检查，自动化构建失败时只写日志并返回错误码。"""
from pathlib import Path
import os
import sys
import tempfile
import traceback


def check_bundle(root):
    required = ("web/index.html", "web/app.css", "web/app.js", "web/queue.js", "web/starter.json", "web/brands.js", "web/brands.css", "web/vendors.json",
                "web/donate/alipay.jpg", "web/donate/wechat.jpg",
                "web/fonts/inter-frozen-medium.otf", "web/fonts/source-han-sans-cn-medium.otf",
                "web/fonts/flags.woff2", "web/fonts/flags-LICENSE.md",
                "web/fonts/license.txt", "assets/xiaomi.png", "assets/logo.ico", "assets/logo_128.png", "PySide6/QtWebEngineProcess.exe")
    for rel in required:
        path = root / rel
        if not path.is_file() or not path.stat().st_size:
            raise FileNotFoundError("缺少程序资源 " + rel)


def run():
    try:
        if getattr(sys, "frozen", False):
            check_bundle(Path(sys._MEIPASS))
        from desktop import main
        return main()
    except Exception:
        report = traceback.format_exc()
        file = Path(tempfile.gettempdir()) / "mirom-startup.log"
        try:
            file.write_text(report, encoding="utf-8")
        except OSError:
            pass
        if sys.stderr:
            sys.stderr.write(report)
        if len(sys.argv) == 1 and os.name == "nt" and os.getenv("QT_QPA_PLATFORM") != "offscreen":
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None, "请完整解压安装包，保留 白熊下载器.exe 旁的 _internal 文件夹。\n"
                "若问题仍存在，可查看启动日志\n" + str(file), "白熊下载器 无法启动", 16)
        return 1


if __name__ == "__main__":
    sys.exit(run())
