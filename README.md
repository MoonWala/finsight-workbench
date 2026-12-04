# FinSight Workbench · 本地投研工作台

FinSight 面向中国公司基本面和行业研究。导入财务表和 PDF 后，可以从研究问题出发，核验数据、比较模型、跟踪异常，并生成能回查原始出处的报告。

[Windows 安装包](https://github.com/MoonWala/finsight-workbench/releases) · [从源码运行](#从源码运行) · [配套 Agent Skills](https://github.com/MoonWala/finsight-research-skills)

## 工作台预览

**项目首页** · 建立真实或合成数据项目，重开历史研究，浏览两份公开研究案例。

![FinSight 项目首页](docs/screenshots/home.png)

**行业案例** · 在中国动力电池的装车、技术路线和竞争格局之间切换。点击 86.9% 等披露值可查看期间、出处和统计口径。

![中国动力电池的技术路线份额和证据](docs/screenshots/industry-case.png)

**模型比较** · 对照同一主体和截止日的两次运行。图表显示基准与当前情景，表格保留参数变化和数值差额。

![合成样本的模型版本对比](docs/screenshots/model-comparison.png)

## 能做什么

| 环节 | 功能 |
| --- | --- |
| 数据与证据 | 导入 CSV、XLSX 和 PDF，按研究截止日查询，保留快照、公告日期及 PDF 原页 |
| 公司与行业 | 财务趋势、同业比较、行业供需和技术路线。内置宁德时代与中国动力电池的公开案例 |
| 异常调查 | 查看规则触发和候选解释，保存调查记录与后续跟踪 |
| 预测与估值 | 编辑行业驱动或 DCF 参数，比较版本、差额和敏感性 |
| 报告 | 复算与审计，从结论回查证据，导出 Markdown、HTML、PDF、图表 CSV 与校验清单 |

## 快速体验

Windows x64 用户从发布页下载安装器后，可通过开始菜单启动。桌面窗口使用 Microsoft Edge WebView2，报告 PDF 导出使用本机 Edge 或 Chrome。[安装与迁移](docs/desktop.md)

第一次打开可以先看「公司案例」和「行业案例」。要重跑分析，新建一个**合成样本**项目，依次打开「数据中心 → 载入内置财务样本」和「研究计划 → 公司基本面 → 解析 → 执行并归档」，最后在「报告中心」执行审计。

## 从源码运行

下面的命令适用于 Windows PowerShell。需要 Python 3.12、Node.js 和 pnpm，已用 Node 24 与 pnpm 11 构建。

```powershell
git clone https://github.com/MoonWala/finsight-workbench.git
cd finsight-workbench
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[knowledge,workbench]'
Push-Location apps/web
pnpm install --frozen-lockfile
pnpm run build
Pop-Location
.\scripts\start_workbench.ps1
```

打开 [http://127.0.0.1:8765](http://127.0.0.1:8765)。网页服务绑定本机回环，默认工作区为 `data/workbench`。前端由 React、TypeScript 和 ECharts 实现，API 使用 FastAPI，研究仓库使用 DuckDB。

```powershell
.\.venv\Scripts\python.exe -m pip install -e '.[test,knowledge,workbench,workbench-test]'
.\.venv\Scripts\python.exe -m pytest -q
```

真实案例使用冻结的公开披露，研究截止日为 2026 年 12 月 2 日。iTendx 当前可通过授权文件接入，实时财务的可用性取决于终端策略、权限和实际回包。[样例报告与底稿](docs/phase7_research_revision.md) · [iTendx 取数核验](docs/data_provider/itendx_research_audit.md)
