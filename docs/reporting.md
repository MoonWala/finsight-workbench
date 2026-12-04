# 研究报告与审计

Phase 7 以 Phase 6 的完整运行 JSON 为输入。公司深度模板展示财务质量、同业、异常、预测和估值。行业深度模板展示研究口径、市场情景、供需、集中度及其他可用结果。专题模板可以承接单独的估值等任务。资料不足时，报告指出缺失环节。预测、模型估值、行业情景、披露数据和异常信号均在正文中标明类型。

## 复跑合成案例

在项目目录运行。示例使用合成公司 A、B、C 和合成汽车行业数据。输出目录须为新目录。

```powershell
$fs = '.\.venv\Scripts\finsight.exe'
$db = 'data/phase7-demo.duckdb'
..venv\Scripts\python.exe scripts/verify_phase7.py research_outputs/phase7-replay --warehouse $db
& $fs report audit research_outputs/phase7-replay/company-run.json --warehouse $db
& $fs report verify research_outputs/phase7-replay/company
```

将 `report build` 的输入换成自有运行归档即可生成相应报告。公司报告请指定生成运行时使用的财务仓库。`--template` 可选 `company`、`industry` 或 `thematic`。默认按研究任务选择。文字说明可用 `--commentary` 传入。

```powershell
& $fs report build research_outputs/phase7-replay/company-run.json --warehouse $db --commentary examples/phase7/company_commentary.json --out research_outputs/company-with-commentary
```

## 报告包

| 文件 | 用途 |
| --- | --- |
| `research_report.md`、`research_report.html` | 正文、图表、结论与原始证据附录。HTML 可离线打开 |
| `evidence_index.json` | 精确数值、日期、口径、公式、证据 ID 及原运行 JSON Pointer |
| `chart_specs.json`、`charts/` | 图表标题、类型、单位、原值、显示值、来源定位及 SVG、CSV |
| `audit_report.json` | 审计状态、错误、缺口、引用覆盖和快照复算结果 |
| `manifest.json` | 输入及导出文件的 SHA-256，可用 `report verify` 核对后续修改 |

在 HTML 中，表格和图表链接到结论 `C…`，结论链接到证据 `E…`。原始 CSV、XLSX 证据显示快照和行号，文档证据显示物理页、区域标识及归档坐标。打开对应的运行 JSON 可继续定位计算输入。显示层统一舍入，原始十进制值和显示值分别保留在索引和图表数据中。单位不同的量分开绘图。

## 独立复算与报告状态

有仓库快照的财务结论以相同截止日、已固定的快照和对应指标版本复算。报告引擎读取 DuckDB RAW 层，核对原文件字节与快照内容 ID，逐项核验主体、报告期、披露日、原始数值和币种单位。财务指标还用仓库分析引擎独立重算，并对账输入字段与系数。模型结果使用归档内明确标注的情景或假设复算。早期运行归档缺少完整预测查询时，仓库证明核对已记录的训练观察值。离线归档复算的范围以每条结论的 `assurance`、`snapshot_verified` 为准。

| 状态 | 处理 |
| --- | --- |
| `pass` | 结构化查核通过，可交接研究者审阅 |
| `review_required` | 有数据缺口、未核对原仓库或其他需复核项。可生成明显标记的草稿 |
| `blocked` | 数值、类型、单位、时点、引用或复算出现实质错误。停止报告生成，并返回审计错误 |

`report audit` 只有 `pass` 返回退出码 0，其他审计状态返回 2。`report build` 对可生成的草稿返回 0，并在输出中保留 `review_required`。`report audit --out <新文件>` 可单独保存错误。`report verify` 比对导出文件哈希，依赖原始清单本身可信。编辑 Markdown、HTML 或图表后，需要修订结构化输入并重新生成。技术审计的范围是已提供的证据与确定性计算，来源真伪及对外发布需另行审核。

定性说明接受机制、研究含义、反证条件、风险或研究建议，每条绑定已有结论 ID。数值由渲染器填入。文本中的独立数字、原始引用、未经验证的一致预期或确定性因果用语会触发审计规则。系统保留原始证据来源，受审计正文只引用其定位。

## PDF 和 MCP

PDF 从已校验的 HTML 使用本机 Chromium 浏览器生成。PDF 是独立文件，原 Markdown 和 HTML 报告包仍可单独核验。浏览器版本和字体可能影响分页。[Chrome 无头打印参考](https://developer.chrome.com/docs/automation-and-testing/headless-cli)

```powershell
$chrome = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
& $fs report pdf research_outputs/phase7-replay/company --browser $chrome --out research_outputs/company-report.pdf
```

FinSight MCP 提供 `audit_report`、`create_chart` 和 `generate_report`。使用工作流的完整响应或已授权原始归档。宿主启动配置中的 `--warehouse` 用于独立复算。MCP 返回文档内容及索引，CLI 负责写入本地导出包。
