# Agent 研究工作流与 MCP

## 运行合成案例

在项目目录运行。输入里的 A、B、C 都是合成主体。

```powershell
$fs = '.\.venv\Scripts\finsight.exe'
$db = 'data/phase6-demo.duckdb'
& $fs warehouse --db $db ingest examples/phase3/financials.csv --data-kind test --origin 'Phase 6 synthetic acceptance'
$request = (Get-Content examples/phase6/company_request.txt -Raw -Encoding UTF8).Trim()
& $fs agent plan --data-kind test $request
& $fs agent run --data-kind test --warehouse $db --request $request
& $fs agent run --data-kind test --plan examples/phase6/valuation_plan.json
```

本地规划器支持带明确主体、报告期和截止日的中文及英文请求。财务期默认年度、合并口径，可显式指定单季、累计、TTM 或母公司。行业名称使用 `行业：光伏` 这类写法。自然语言中的营收或净利润预测使用财务原字段及朴素基准。行业测算、其他预测模型、回测和估值需按 `finsight agent schema` 提交经确认的计划及结构化输入。上市公司名称及竞争对象需要准确的本地 ID，工具按 ID 和可得信息验证主体。

`plan` 返回计划及各任务的数据要求。`run` 默认将完整 JSON 存到 `research_outputs/agent/<run_id>.json`。`plan_sha256` 和每步的输入哈希用于核对重放时的参数。结构化任务请同时保留原始计划。证券资料读取沿用仓库、报告期、数据环境、快照和披露日规则。可指定 `snapshot_ids` 和带时区的 `retrieved_by`。文档搜索按证据库记录的公布日筛选。缺失原因、工具输入摘要与结果指针、耗时、结论和证据随运行一起存档。

| 状态 | 含义 | CLI 退出码 |
| --- | --- | --- |
| `COMPLETED` | 请求的步骤均可执行。个别指标或假设仍可能需复核，见审计及各步骤诊断 | 0 |
| `PARTIAL_SUCCESS` | 保留已完成结果，部分输入或阶段有缺口 | 2 |
| `DATA_INSUFFICIENT` | 关键数据或模型假设缺失 | 2 |
| `WAITING_FOR_USER` | 需要确认输入字段或口径 | 2 |
| `PERMISSION_REQUIRED`、`FAILED` | 来源环境不匹配、读取权限或计算失败 | 1 |
| `CANCELLED` | Python 调用方在阶段边界请求结束 | 130 |

## Codex 和其他 MCP 客户端

在客户端 MCP 配置中为测试和真实环境各使用独立服务器。以下是 Codex TOML 配置的测试示例。启动前按上节导入示例库。正式使用时为数据目录设置适当的本地访问权限。

```toml
[mcp_servers.finsight_test]
command = 'C:\Projects\finsight-workbench\.venv\Scripts\finsight.exe'
args = ['mcp', '--data-kind', 'test', '--warehouse', 'C:\Projects\finsight-workbench\data\phase6-demo.duckdb', '--output-dir', 'C:\Projects\finsight-workbench\research_outputs\agent']
startup_timeout_sec = 20
tool_timeout_sec = 90
```

如需检索本地证据库，在启动参数中增加 `--documents` 和库的绝对路径。可省略 `--output-dir` 以关闭 MCP 归档。MCP 客户端发送结构化参数，数据库和归档路径由宿主启动参数绑定。各工具的请求 JSON Schema 和输出信封由 `tools/list` 提供。`tools/call` 同时返回 `structuredContent` 和文本形式的 JSON。通讯通过子进程 UTF-8 stdio，并支持 `2025-11-25` 和 `2025-06-18` 握手式协议。[MCP stdio 规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) · [MCP 工具规范](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

- 简单需求调用 `research_from_text`。复杂需求先确认主体、截止日、来源和假设，再用 `run_research`。有清晰研究问题时也可逐个调用专业工具。
- 工作流默认返回状态、计划、结论、结论证据、缺口和步骤记录。指定 `detail: "full"` 获取完整中间结果。配置归档时，完整运行可用 `run_id` 在宿主归档目录定位。
- 专业工具覆盖财务读取与质检、指标、同业、行业框架、规模、供需、集中度、文档检索与表格候选、异常、归因、预测、回测、DCF 和可比估值。模型输出仍需结合审计和口径说明。

## Skills

每项技能保存在项目 `skills/<技能名>/SKILL.md`。可让宿主加载该技能目录，或在对话中明确指定要读取的文件。使用项目目录作为工作目录，保留技能、参考和文档的相对位置。

| 技能 | 用途 |
| --- | --- |
| `finsight-research` | 综合计划、执行、证据与缺口汇总 |
| `finsight-industry`、`finsight-company`、`finsight-competitor` | 行业、公司经营财务和同业研究 |
| `finsight-data-governance`、`finsight-fundamental-detective` | 时点、版本、指标与异常核查 |
| `finsight-forecast`、`finsight-valuation` | 预测、滚动检验、情景与估值 |
| `finsight-report`、`finsight-review` | 用结构化结果准备报告草稿并复核 |

语言模型由调用宿主提供，可使用 Skills 把开放式需求整理为已审查计划。FinSight 进程的本地规划器与执行器均离线运行，运行记录的 `model_calls` 与 `model_cost` 仅描述该进程自身。报告工具可从完整运行生成带图表和证据的报告，并使用宿主配置的原财务仓库复算。[报告与审计指南](reporting.md)
