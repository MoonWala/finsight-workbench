# FinSight Workbench · 本地投研工作台

**简体中文** · [English](README.en.md)

FinSight 是用于上市公司基本面和产业研究的本地工作台。围绕一个研究问题，你可以把财务观察、公告和行业资料放进同一个项目，拆解经营和现金流，比较预测假设，再把每条重要结论追到原始证据。

内置案例选用了 **A 股上市公司宁德时代（300750.SZ）和中国动力电池行业**。公司案例使用境内上市公司披露的财报与公告，行业案例使用有明确地域和时间范围的公开统计。其他市场的企业和行业也可使用自备数据，前提是将主体、财务期间、币种、单位和统计口径映射到项目格式。跨市场比较需要先确认会计、汇率和披露时点的可比性。

[Windows 安装包](https://github.com/MoonWala/finsight-workbench/releases/tag/v0.2.0) · [输入与接口](#数据来源与接口) · [从源码运行](#从源码运行) · [配套 Agent Skills](https://github.com/MoonWala/finsight-research-skills)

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
| 数据与证据 | 导入 CSV、XLSX 和 PDF。按研究截止日查询，保留来源、快照、公告日期和 PDF 原页 |
| 公司与行业 | 对比营收、毛利率、现金流和运营资本，核对同行可比性。通过行业案例查看需求、技术路线、供给及竞争格局 |
| 异常调查 | 查看触发规则、观察值和备选解释，保存调查过程、反证和跟踪状态 |
| 预测与估值 | 编辑行业驱动或 DCF 参数，保存每次运行，比较两组参数、结果差额和敏感性 |
| 报告 | 复算与审计，从结论回查数据或 PDF 原页，导出 Markdown、HTML、PDF、图表 CSV 与校验清单 |

## 数据来源与接口

| 数据来源 | 目前怎么使用 |
| --- | --- |
| 年报、季报、公告、行业协会和官方统计 | 公告或研报 PDF 用作可定位原页的证据。可对账的财务数据整理成 CSV 或 XLSX，行业统计按模型所需字段填入 |
| 通达信 iTendx 终端和 Excel 插件 | 可以从终端查看财务、行业及资讯来源。把账户允许导出的数据保存为数值表格，再按字段模板导入 |
| 其他金融终端、企业内部表格和结构化数据 | 将授权导出映射为同一财务表格式，补齐主体、公告日期、可得日期、币种、单位和来源 |
| TQ 本地 HTTP、官方 Python SDK、TdxAiData、供应商远程 MCP | 属于通达信侧的程序化取数路径。当前发布版以授权文件导入为主，原生直连仍待集成。单机核验曾获得证券基础及快照字段，专业财务尚未得到可入库的数据 |

在工作台选择 **数据中心 → 财务数据导入**，用[示例 CSV](examples/phase3/financials.csv)核对表头，填写数据来源，必要时指定 XLSX 工作表。Excel 插件数据需要先刷新并保存已经求值的数值。导入后可以检查数据快照和截止日可得的数据。PDF 文档可在同页单独导入。[iTendx 入口、验证范围与导入示例](docs/data_provider/itendx_research_audit.md)

两种接口分别服务于应用和 Agent。**工作台 HTTP API**在本机提供项目、财务、文档、运行和报告操作。**FinSight 本地 MCP**向 Agent 暴露研究工具，接收已配置的财务库和证据库。后者可通过下方的配套 Skills 使用。[CLI 与 MCP 配置](docs/agent.md) · [FinSight Research Skills](https://github.com/MoonWala/finsight-research-skills)

## 快速体验

Windows x64 用户从发布页下载安装器后，可通过开始菜单启动。桌面窗口使用 Microsoft Edge WebView2，报告 PDF 导出使用本机 Edge 或 Chrome。[安装与迁移](docs/desktop.md)

第一次打开可以先看「公司案例」和「行业案例」。要完整重跑一次研究，可以按下面顺序操作。

1. 新建**合成样本**项目，在「数据中心」载入内置财务样本。
2. 在「研究计划」选择公司基本面，解析并执行，保存本次运行。
3. 打开「运行结果」，查看财务、对照及证据。调整模型参数再执行，就能比较两次版本。
4. 在「报告中心」做审计，查看引用的来源并按需导出。

## 公开案例与底稿

- **宁德时代**。把销量、单位经济、经营现金流和营运资本放在一起研究，核对收入增长如何反映在现金回款里。[公司报告 PDF](examples/phase7/real_battery/artifacts/CATL.pdf)
- **中国动力电池**。按年度和月度查看装车、材料路线、厂商份额及产销流向，保留披露事实和情景假设的各自口径。[行业报告 PDF](examples/phase7/real_battery/artifacts/China-Power-Battery.pdf)

案例使用截至 2026 年 12 月 2 日的公开资料。底稿和核验清单随案例提供。[报告、底稿与文件哈希](docs/phase7_research_revision.md)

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

## 运行验证

```powershell
.\.venv\Scripts\python.exe -m pip install -e '.[test,knowledge,workbench,workbench-test]'
.\.venv\Scripts\python.exe -m pytest -q
```
