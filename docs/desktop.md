# Windows 桌面版

从 [GitHub Releases](https://github.com/MoonWala/finsight-workbench/releases) 下载安装器。应用默认按当前用户安装，首次运行需要 Microsoft Edge WebView2 Runtime，PDF 输出使用已安装的 Edge 或 Chrome。安装包当前未签署 Authenticode。

研究工作区默认位于 `%LOCALAPPDATA%\FinSight\Workspace`，与安装目录独立。卸载保留工作区。桌面窗口退出后，内置研究服务释放本机端口。

## 迁移源码版工作区

关闭旧工作台。下面以旧源码仓库和新桌面工作区为例。迁移会校验文件哈希并保留源工作区，目标路径需要尚未创建。

```powershell
$exe = "$env:LOCALAPPDATA\Programs\FinSight\FinSightApp\FinSight.exe"
$from = 'C:\Projects\finsight-workbench\data\workbench'
$to = "$env:LOCALAPPDATA\FinSight\Workspace"
& $exe --migrate-from $from --workspace $to --migrate-only
```

## 构建与测试安装器

完成 [源码安装和前端构建](../README.md#从源码运行)，再安装桌面依赖，并指定 NSIS 的 `makensis.exe`。

```powershell
.\.venv\Scripts\python.exe -m pip install -e '.[knowledge,workbench,desktop-build]'
.\scripts\build_desktop.ps1 -Makensis 'C:\Tools\NSIS\makensis.exe' -Output dist/release
.\.venv\Scripts\python.exe scripts/verify_desktop.py dist/release/FinSight-Workbench-0.2.0-Windows-x64-Setup.exe research_outputs/desktop-verification
```

安装验收覆盖 Windows 11 x64 上的独立中文路径、原生窗口、报告 PDF、迁移、覆盖安装、卸载保留数据及退出释放端口。
