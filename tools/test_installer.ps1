# 仅在一次性 Windows 构建机上测试正式安装包。
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted') {
    throw '安装验收需要临时 GitHub Windows 构建机'
}
$version = python -c "import mirom; print(mirom.VERSION)"
$betaNumber = python -c "import mirom; print(mirom.BETA_NUMBER)"
$packageVersion = if ([int]$betaNumber -gt 0) { "$version-beta.$betaNumber" } else { $version }
$setup = Get-Item -LiteralPath $env:WHITEBEAR_SETUP
$default = 'C:\Program Files\白熊下载器'
$desktop = [Environment]::GetFolderPath('CommonDesktopDirectory')
$startMenu = [Environment]::GetFolderPath('CommonPrograms')
$startup = [Environment]::GetFolderPath('CommonStartup')
$shortcut = Join-Path $desktop '白熊下载器.lnk'
$menuLink = Join-Path $startMenu '白熊下载器.lnk'
$loginLink = Join-Path $startup '白熊下载器（登录时启动）.lnk'
$presenceFile = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'MiRom\presence.json'
$root = Join-Path $env:RUNNER_TEMP "WhiteBear-$([guid]::NewGuid())"
$custom = Join-Path $root '自选目录 with spaces\白熊下载器'
$uninstallKey = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{BB379621-7E40-4D13-96BB-D1DF2ADFA156}_is1'
foreach ($item in @($default, $shortcut, $menuLink, $loginLink, $uninstallKey, $root, $presenceFile)) {
    if (Test-Path -LiteralPath $item) { throw "验收路径已存在 $item" }
}
$null = New-Item -Path $root -ItemType Directory
# WScript.Shell 在非中文系统上可能把中文 .lnk 名称或目标转换为空字符串。
$shell = New-Object -ComObject Shell.Application
$env:QT_QPA_PLATFORM = 'offscreen'
$env:QTWEBENGINE_CHROMIUM_FLAGS = '--disable-gpu'

function Invoke-SetupProcess([string]$File, [string[]]$Arguments) {
    $process = Start-Process -FilePath $File -ArgumentList $Arguments -WindowStyle Hidden -PassThru
    if (-not $process.WaitForExit(180000)) { throw "进程未按时退出 $File" }
    if ($process.ExitCode -ne 0) { throw "退出码 $($process.ExitCode) $File" }
}

function Test-InstalledCopy([string]$Directory, [bool]$AutoStart) {
    $exe = Join-Path $Directory '白熊下载器.exe'
    $app = Get-Item -LiteralPath $exe
    if ($app.VersionInfo.ProductVersion -ne "$version.0") { throw '已安装程序版本不匹配' }
    if ((Get-FileHash -LiteralPath $exe).Hash -ne (Get-FileHash -LiteralPath 'dist\白熊下载器\白熊下载器.exe').Hash) {
        throw '安装前后的程序不一致'
    }
    if ((Test-Path -LiteralPath $loginLink) -ne $AutoStart) { throw '自启动设置不符' }
    $links = @($shortcut, $menuLink)
    if ($AutoStart) { $links += $loginLink }
    foreach ($path in $links) {
        if (-not (Test-Path -LiteralPath $path)) { throw "缺少快捷方式 $path" }
        $folder = $shell.NameSpace([IO.Path]::GetDirectoryName($path))
        $item = $folder.ParseName([IO.Path]::GetFileName($path))
        if (-not $item.IsLink) { throw "无法读取快捷方式 $path" }
        $link = $item.GetLink()
        $target = [Environment]::ExpandEnvironmentVariables($link.Path)
        $working = [Environment]::ExpandEnvironmentVariables($link.WorkingDirectory).TrimEnd('\')
        Write-Host "快捷方式 $path -> $target  工作目录 $working"
        if ($target -ne $exe -or $working -ne $Directory) {
            throw "快捷方式与安装目标不符，预期 $exe 和 $Directory"
        }
    }
    if ((Get-ItemProperty -LiteralPath $uninstallKey).DisplayVersion -ne $packageVersion) { throw '缺少卸载记录或版本不符' }
    $shot = Join-Path $root "$([guid]::NewGuid()).png"
    Invoke-SetupProcess $exe @('--shot', ('"{0}"' -f $shot))
    if ((Get-Item -LiteralPath $shot).Length -lt 10000) { throw '安装后的界面未能渲染' }
    Write-Host "安装和启动通过  $Directory  自启动=$AutoStart"
}

$quiet = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART')
function Test-Uninstall([string]$Directory) {
    $uninstaller = Join-Path $Directory 'unins000.exe'
    Invoke-SetupProcess $uninstaller $quiet
    foreach ($path in @($shortcut, $menuLink, $loginLink, $uninstallKey, (Join-Path $Directory '白熊下载器.exe'))) {
        if (Test-Path -LiteralPath $path) { throw "卸载不完整 $path" }
    }
    Write-Host "卸载通过  $Directory"
}

Invoke-SetupProcess $setup.FullName $quiet
Test-InstalledCopy $default $false
if (Test-Path -LiteralPath $presenceFile) { throw '静默安装或截图不应启用状态同步' }
# Exercise the two original-user setup actions on the disposable runner, without opening
# a normal session or printing the per-installation credential.
$exe = Join-Path $default '白熊下载器.exe'
Invoke-SetupProcess $exe @('--setup-presence','on')
$saved = Get-Content -LiteralPath $presenceFile -Raw | ConvertFrom-Json
if ($saved.enabled -ne $true -or $saved.key.Length -ne 64) { throw '安装页勾选未保存' }
Invoke-SetupProcess $exe @('--setup-presence','off')
Invoke-SetupProcess $exe @('--setup-presence','on')
$saved = Get-Content -LiteralPath $presenceFile -Raw | ConvertFrom-Json
if ($saved.enabled -ne $false -or $saved.key) { throw '重装覆盖了已关闭的同步设置' }
Write-Host '静默安装、安装助手、取消与重装偏好检查通过'
Test-Uninstall $default
Invoke-SetupProcess $setup.FullName ($quiet + @(('/DIR="{0}"' -f $custom), '/TASKS="autostart"'))
Test-InstalledCopy $custom $true
$keep = Join-Path $custom '用户的文件.txt'
Set-Content -LiteralPath $keep -Value 'keep'
Invoke-SetupProcess $setup.FullName ($quiet + @('/TASKS=""'))
Test-InstalledCopy $custom $false
Test-Uninstall $custom
if ((Get-Content -LiteralPath $keep -Raw).Trim() -ne 'keep') { throw '卸载误删了非安装文件' }
