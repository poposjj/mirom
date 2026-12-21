"""从可编辑的白熊图标矢量源生成应用素材和 Windows 多分辨率图标。"""
import os
import struct

from _console import force_utf8

force_utf8()
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage,QPainter,QGuiApplication,QFontDatabase
from PySide6.QtSvg import QSvgRenderer

ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
SRC = os.path.join(ASSETS,"whitebear.svg")


def render_logo():
    font = os.path.join(os.path.dirname(ASSETS),"web","fonts","inter-frozen-medium.otf")
    if QFontDatabase.addApplicationFont(font)<0:
        raise ValueError("无法载入图标字体")
    renderer = QSvgRenderer(SRC)
    if not renderer.isValid():
        raise ValueError("无法加载品牌图标")
    image = QImage(2048,2048,QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    return image


def scaled(img, size):
    return img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def write_ico(path, img, sizes=(16, 24, 32, 48, 64, 128, 256)):
    """
    手写多分辨率 ICO。

    ★ 为什么要自己拼: Qt 的 ico 写入器只会存【单张】图。而 Windows 会在不同场合
      挑不同尺寸 —— 任务栏 32、桌面大图标 256、Alt+Tab 48、资源管理器小图标 16。
      只塞一张 256 的话, 小尺寸是系统硬缩出来的, 会糊。
      ICO 容器本身很简单: 6 字节头 + 每张 16 字节目录项 + 图像数据。
      Vista 以后允许目录项直接放 PNG 数据, 所以不用自己做 BMP/掩码。
    """
    blobs = []
    for s in sizes:
        tmp = os.path.join(ASSETS, "_tmp_%d.png" % s)
        scaled(img, s).save(tmp, "PNG")
        with open(tmp, "rb") as f:
            blobs.append((s, f.read()))
        os.remove(tmp)

    n = len(blobs)
    header = struct.pack("<HHH", 0, 1, n)          # reserved, type=icon, count
    offset = 6 + 16 * n
    entries, data = b"", b""
    for s, blob in blobs:
        dim = 0 if s >= 256 else s                 # 256 在 ICO 里用 0 表示
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32,
                               len(blob), offset)
        data += blob
        offset += len(blob)
    with open(path, "wb") as f:
        f.write(header + entries + data)
    return [s for s, _ in blobs]


def main():
    if not os.path.exists(SRC):
        raise SystemExit("缺少源图: %s" % SRC)
    print("源图: %s" % SRC)
    _app = QGuiApplication.instance() or QGuiApplication([])
    img = render_logo()

    made = []
    # 小尺寸用稍大的留白, 否则在 16px 下圆角会贴边显得很挤
    for size in (16, 24, 32, 48, 64, 128, 256, 512):
        out = os.path.join(ASSETS, "logo_%d.png" % size)
        # ★ 先写临时文件再原子替换。
        #   踩过的坑: 用 PowerShell 的 `| Select-Object -First N` 截断本脚本输出时,
        #   管道提前关闭会导致进程被杀 —— 而 logo_16 恰好是第一个被保存的文件,
        #   于是留下一个 0 字节的 png, 打进包里就是"没有 16px 图标"。
        #   直接 save(out) 是"先清空再写", 被杀就必然留空文件; 写 tmp 再 replace
        #   的话, 最坏情况也只是保留上一次的完整文件。
        tmp = out + ".tmp"
        if not scaled(img, size).save(tmp, "PNG"):
            raise SystemExit("写图标失败: %s" % tmp)
        if os.path.getsize(tmp) == 0:
            raise SystemExit("图标写出来是空的: %s" % tmp)
        os.replace(tmp, out)
        made.append(out)
    # 主图 = 512, 代码里按需缩放
    main_png = os.path.join(ASSETS, "logo.png")
    _t = main_png + ".tmp"
    scaled(img, 512).save(_t, "PNG")
    if os.path.getsize(_t) == 0:
        raise SystemExit("主图写出来是空的")
    os.replace(_t, main_png)
    made.append(main_png)

    ico = os.path.join(ASSETS, "logo.ico")
    ico_tmp = ico + ".tmp"
    sizes = write_ico(ico_tmp, img)
    if os.path.getsize(ico_tmp) == 0:
        raise SystemExit("图标文件写出来是空的")
    os.replace(ico_tmp, ico)
    made.append(ico)

    # 最后再统一体检一遍: 任何一个资源是 0 字节都必须当场失败。
    # 静默产出一个空图标, 表现是"打包出来某个尺寸没图标", 极难定位。
    bad = [os.path.basename(p) for p in made if os.path.getsize(p) == 0]
    if bad:
        raise SystemExit("以下图标是 0 字节, 生成失败: %s" % ", ".join(bad))

    print("\n产出:")
    for p in made:
        print("  %-34s %7d 字节" % (os.path.basename(p), os.path.getsize(p)))
    print("  %-34s %7d 字节  尺寸=%s" % (os.path.basename(ico),
                                         os.path.getsize(ico), sizes))


if __name__ == "__main__":
    main()
