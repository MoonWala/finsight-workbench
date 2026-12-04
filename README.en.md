# FinSight Workbench

[简体中文](README.md) · **English**

FinSight is a local workbench for listed-company fundamentals and industry research. A project brings financial observations, filings and industry evidence together so you can investigate operating performance, test forecast assumptions and trace report conclusions to their sources.

The built-in cases cover **CATL (300750.SZ), a mainland China A-share issuer, and China's power-battery industry**. They use issuer disclosures and public industry statistics with documented coverage. You can also bring data for other companies or markets after mapping the entity, reporting period, currency, units and reporting basis. Cross-market comparisons require checking accounting, currency and disclosure timing.

[Windows installer](https://github.com/MoonWala/finsight-workbench/releases/tag/v0.2.0) · [Data sources and interfaces](#data-sources-and-interfaces) · [Run from source](#run-from-source) · [Companion Agent Skills](https://github.com/MoonWala/finsight-research-skills)

## Workbench preview

**Projects** · Start a real-data or synthetic project, reopen an archived run and inspect the two public cases.

![FinSight project home](docs/screenshots/home.png)

**Industry evidence** · Explore deployment, battery chemistries and competition. Select a published value to see its observation period, scope and source.

![China power-battery chemistry share and evidence](docs/screenshots/industry-case.png)

**Model comparison** · Compare two runs for the same subject and cutoff. See the baseline, revised scenario, changed inputs and numerical differences.

![Model version comparison using synthetic data](docs/screenshots/model-comparison.png)

## What you can do

| Stage | Capabilities |
| --- | --- |
| Data and evidence | Import CSV, XLSX and PDF files. Query by research cutoff and retain snapshots, announcement dates and original PDF pages |
| Company and industry research | Review revenue, gross margin, cash flow, working capital and peer comparability. Explore demand, chemistry, supply and competition in the public industry case |
| Anomaly investigation | Review triggered rules, observations and alternative explanations. Save investigation notes, counterevidence and follow-up status |
| Forecasting and valuation | Edit industry drivers or DCF parameters. Keep run versions and compare assumptions, results and sensitivities |
| Reporting | Recompute and audit results, trace claims to evidence, and export Markdown, HTML, PDF, chart CSVs and a manifest |

## Data sources and interfaces

| Source | How to use it today |
| --- | --- |
| Issuer filings, exchange announcements and public industry statistics | Ingest PDFs for page-level citations, map financial observations to CSV or XLSX, and use industry figures as structured model inputs |
| TongdaXin iTendx terminal and Excel add-in | Locate financial, industry and research data. Save an authorised export as a value-only table, map its fields and import it |
| Other terminals, internal workbooks and structured data | Use the same file schema for authorised exports, including entity, currency, scale, publication and availability dates, and origin |
| Local TQ HTTP, the vendor Python SDK, TdxAiData and vendor remote MCP | These are TongdaXin acquisition channels. The current release uses authorised file import. Native connectors are pending. A local probe obtained some instrument and quote fields, while specialised financial requests yielded no usable records |

In the Workbench, go to **Data Center → Import Financials**, follow the [sample CSV header](examples/phase3/financials.csv), enter the origin, and select the worksheet when required. Refresh an Excel add-in workbook in Excel and export evaluated values before import. Inspect the resulting snapshot and the observations available by your cutoff. Upload PDFs separately as research evidence. [iTendx channels, tested coverage and import walkthrough](docs/data_provider/itendx_research_audit.en.md)

The **Workbench HTTP API** serves local projects, financial inputs, documents, runs and reports. The **FinSight local MCP server** exposes research tools for a configured financial warehouse and document library to an agent host. [CLI and MCP setup](docs/agent.md) · [FinSight Research Skills](https://github.com/MoonWala/finsight-research-skills)

## Quick start

Download the Windows x64 installer and launch FinSight from the Start menu. The desktop window uses Microsoft Edge WebView2. PDF export uses a local Edge or Chrome installation. [Installation and workspace migration](docs/desktop.md)

Open either public case to browse its evidence. To run a complete workflow, create a **synthetic** project, load the bundled financial sample in the Data Center, select the company fundamentals plan, and execute and archive the run. Open the results and use the Report Center to audit and export. The current application interface is in Simplified Chinese.

## Public cases and data ledgers

- **CATL (300750.SZ)** follows volumes, unit economics, operating cash flow and working capital. [Company report PDF](examples/phase7/real_battery/artifacts/CATL.pdf)
- **China's power-battery industry** covers installation volumes, chemistry, market shares and supply flows, with separately labelled scenario assumptions. [Industry report PDF](examples/phase7/real_battery/artifacts/China-Power-Battery.pdf)

The cases use public information through December 2, 2026. Their audited artifacts include data ledgers and file hashes. [Source ledger CSV](examples/phase7/real_battery/artifacts/source-ledger.csv) · [Verification manifest](examples/phase7/real_battery/artifacts/checks.json)

## Run from source

The following commands use Windows PowerShell. Install Python 3.12, Node.js and pnpm. The build was verified with Node 24 and pnpm 11.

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

Open [http://127.0.0.1:8765](http://127.0.0.1:8765). The service binds to loopback and defaults to `data/workbench`. The interface uses React, TypeScript and ECharts, with a FastAPI service and DuckDB for research data.

## Run the tests

```powershell
.\.venv\Scripts\python.exe -m pip install -e '.[test,knowledge,workbench,workbench-test]'
.\.venv\Scripts\python.exe -m pytest -q
```
