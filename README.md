<div align="center">

<img src="assets/logo_256.png" width="128" alt="mirom">

# mirom

**小米 ROM 下载加速器**

**by poposjj**

[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)]()
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey.svg)]()

</div>

---

## mirom 2.0.0

[下载 Windows 64 位版](https://github.com/poposjj/mirom/releases/latest) · [更新日志](CHANGELOG.md) · [问题反馈](https://github.com/poposjj/mirom/issues/new/choose)

mirom 用来下载小米公开的 ROM 文件。支持 MIUI 和 HyperOS 的完整包、增量包与线刷包。程序会检查服务器能否正确返回分段数据，根据文件大小、网络表现和磁盘类型选择连接数。

## 使用

1. 解压整个 `mirom-2.0.0-win64.zip`，保留 `_internal` 目录，双击 `mirom.exe`。
2. 从 ROM 索引页的下载按钮复制公开的文件直链，粘贴到主界面。确认机型、地区和目标版本，增量包还要核对起始版本。
3. 在「保存到」旁选择目录。如果来源提供完整的 32 位 MD5，粘贴到右侧。更换链接会清空旧值。
4. 按 Enter 或 F5 开始下载。仅想测试线路时，点击「仅测速」。测速会用到少量或多段实际网络数据，不写入 ROM 文件。
5. 下载结束后查看结果。界面会区分完整 MD5 一致、前缀一致、未校验和校验失败。校验失败的文件请勿使用。

![mirom 2.0.0 界面，曲线为演示数据](assets/screenshot.png)

### 常用操作

| 操作 | 作用 |
| --- | --- |
| Ctrl+L / Ctrl+O | 定位到链接输入框 / 打开当前下载目录 |
| Ctrl+, | 修改并发数、限速、代理、校验与预分配设置 |
| F6 | 下载期间暂停或继续。正在写入的分片可能需要一点时间才能停下 |
| Esc | 请求取消，等待引擎处理断点。校验阶段请等待结束 |
| 冻结图表 | 暂停刷新曲线，继续记录采样。切换到「全程」可看本次完整记录 |
| 导出 CSV | 保存探测和调优结果。执行过下载时还会包含速度时序 |

### 同名文件与断点

- 有配对的 `.mirom.json` 断点时，选择相同目录和链接可继续下载。请保留数据文件和断点。
- 无断点的同名文件可选只校验、下载副本、覆盖重下或取消。只校验无须联网，校验失败也不会覆盖原件。
- 完整哈希优先于文件名中的十位前缀。没有可比对的值时会提示未校验。MD5 只能辅助判断文件是否一致，不能证明发布者身份。
- 默认目录是用户目录下的 `Downloads/Roms`。设置与调优缓存分别保存在 `.mirom_gui.json` 和 `.mirom_tune.json`。配置代理时注意本地设置包含代理地址。

## 命令行

```bash
python mirom.py "文件直链" --probe
python mirom.py "文件直链" -o Roms --max-conns 8 --limit 0.25
python mirom.py "文件直链" -o Roms --md5 "来源提供的32位十六进制值"
python mirom.py "文件直链" -o Roms --verify-only
python mirom.py --help
```

| 参数 | 作用 |
| --- | --- |
| `--conns N` / `--max-conns N` | 手动指定连接数 / 设置自动调优上限。磁盘策略仍然生效 |
| `--single` / `--multi` | 只用最快候选线路 / 多线路共享连接预算。两者互斥 |
| `--retune` / `--budget N` | 忽略缓存 / 控制并发调优的总时间预算（秒） |
| `--limit N` | 正式下载的总限速，单位 MB/s，0 表示不限速。首段探测单独计量 |
| `--proxy URL` | HTTP 代理。未填写时读取 HTTPS_PROXY 或 HTTP_PROXY 环境变量 |
| `--no-prealloc` | 只设置文件逻辑长度，跳过主动分配磁盘空间 |
| `--save-as NAME` | 使用另一个文件名，重名时生成新副本 |
| `--force` | 忽略断点，从头下载，可能覆盖已有文件 |
| `--no-verify` | 跳过自动前缀校验。显式提供的完整 MD5 仍会核对 |

Windows 图形程序可执行 `mirom.exe --selftest` 和 `mirom.exe --diag 报告.txt`。无控制台时自检日志写入临时目录的 `mirom_selftest.txt`。

## 常见问题

**粘贴网页地址为什么不能开始？** 请从下载按钮复制文件地址。路径应当包含版本目录和以 .zip、.tgz 或 .tar.gz 结尾的文件名。工具不解析网页、不处理登录。带查询参数的链接限原始节点使用，避免转发参数。

**为什么出现 403、429 或范围不匹配？** 该节点当前拒绝访问、要求降低请求频率，或不支持可靠的分段读取。请检查公开链接是否有效，按站点提示稍后再试。仅收到 HTTP 206 不能证明内容可用。

**怎么提高速度？** 建议先用默认值。网络抖动大时可降低自动并发上限，换网络后可重新调优。如果多线路聚合导致速度下降，请关闭它。多开连接不会保证加速。

**怎样反馈问题？** 使用「工具」菜单运行引擎自检或导出诊断报告。分享文件前请检查日志中的本机路径、链接及其他个人信息。

## 内部实现

- 探测先请求两个字节，核对 HTTP 状态、Content-Range 和响应长度，再取最多 1 MiB 的样本。服务器忽略 Range 时立即放弃该响应。镜像的文件总长必须相同，写入前还会逐段核对返回范围。
- 小于 512 MiB 的包、手动并发和限速任务优先复用首段样本，减少重复测速。大包每个节点额外读取最多 4 MiB 建立单连接基准，再分档比较吞吐和波动。各节点爬坡合计最多读取文件的 10%，上限 256 MiB，同时受时间预算约束。缓存有效期 24 小时，复用时保留原测量时间。
- 以 1 MiB 为单位记录完整数据，恢复时只排队缺失区间。进度包含已有数据，平均速度只统计本次新增字节。任务分别持有网络配置、回调和文件锁。
- 文件长度相同并不能证明内容一致。需要更强的完整性检查时请提供可信来源的完整校验值。不要将不同版本的文件和断点配对。

## 这些结论是怎么来的

[小米 ROM 索引 dijun](https://mirom.ezbox.idv.tw/phone/dijun/) 中有完整包、增量包和线刷包，[duchamp](https://mirom.ezbox.idv.tw/phone/duchamp/) 也有使用连字符分隔校验前缀的文件。[另一索引的 dada 示例](https://xiaomirom.com/download/xiaomi-15-dada-stable-OS4.0.0.9.XOCEUXM/) 可能缺少完整 MD5。网页列出的链接、域名和校验值会变化，程序根据实际响应判断可用性。

分段检查参考 [RFC 9110 第 14.4 节](https://www.rfc-editor.org/rfc/rfc9110.html#section-14.4)。离线测试使用模拟 HTTP 响应覆盖断点、异常状态、内容范围与完整性。界面示例使用模拟曲线，实际速度以本机测量为准。

## 项目结构

```
mirom/
├── mirom.py                    引擎与命令行接口（跨平台，仅用标准库）
├── mirom_gui.py                图形界面
├── vdesk.py                    Windows 虚拟桌面支持
├── requirements.txt            图形界面依赖，引擎本身无依赖
├── CHANGELOG.md                更新日志与开发记录
├── LICENSE
├── assets/                     图标资源
├── docs/使用说明.txt            纯文本使用说明
├── .github/
│   ├── workflows/build.yml     持续集成：测试 → 打包 → 发布
│   ├── ISSUE_TEMPLATE/         问题反馈模板
│   └── PULL_REQUEST_TEMPLATE.md
├── tests/
│   ├── test_download.py        离线下载与数据完整性测试
│   ├── test_edge.py            边界条件测试
│   ├── test_settings.py        设置系统与界面流程测试
│   └── test_gui_buttons.py     界面元素遍历测试
└── tools/
    ├── build.py                打包逻辑
    ├── 打包.bat                 打包入口
    ├── make_logo.py            图标生成
    ├── version_info.txt        可执行文件属性信息
    ├── publish_github.py       源码发布
    └── release_github.py       发行包发布
```

### 从源码运行

```bash
pip install -r requirements.txt
python mirom_gui.py
```

仅使用命令行时不需要安装任何依赖，`mirom.py` 只使用标准库。

### 打包

双击 `tools\打包.bat`，建议使用 64 位 Python 3.12。

打包逻辑只保留一份，即 `tools/build.py`，本地与持续集成均调用它。如果将那一长串模块排除参数在两处各写一遍，某次只修改其中一处，两边的产物就会出现差异。

```bash
python tools/build.py              # 完整打包
python tools/build.py --zip        # 打包并生成压缩包
python tools/build.py --skip-logo  # 跳过图标生成
```

### 测试

```bash
python mirom.py --selftest          # 引擎自检
python tests/test_edge.py           # 边界条件，不需要网络
python tests/test_settings.py       # 界面与设置，不需要网络
python tests/test_gui_buttons.py    # 离屏按钮与快捷键测试
python tests/test_download.py       # 离线模拟下载与续传
```

### 持续集成

仓库包含 GitHub Actions 工作流，无需 Windows 环境也能获得可执行文件：

- 日常推送到 `main` 时运行测试与打包，产物位于 Actions 页面的 Artifacts 中。仅当提交标题精确匹配 `release: mirom v<当前版本号>` 时自动创建对应的 Release，已发布版本不会被覆盖
- 推送 `v*` 标签 —— 额外创建 Release 并附上压缩包
- 手动触发 —— 在 Actions 页面选择 Run workflow

工作流在构建之后会再次校验产物本身：可执行文件的属性信息、内嵌图标的帧数、资源目录中是否存在空文件。仅确认构建无报错是不够的。

---

## 免责声明

- 本工具仅用于加速下载小米官方服务器上的公开文件，不修改、不重新打包、不绕过授权。
- 内置节点使用小米下载域名和对象存储。添加自定义镜像前请核实其可信度。
- 刷机存在风险，请自行确认机型与固件匹配。本工具不对刷机后果负责。
- 请遵守小米的服务条款与当地法律法规。

## License

MIT © 2026 poposjj

---

<div align="center">

**mirom** · by **poposjj** · MIT License

</div>
