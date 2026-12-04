# Phase 1 数据字典

## 文件模板

使用 UTF-8 CSV 或 XLSX，首行为字段名。一个文件可以包含多个实体、报告期和已披露修订。同一行的金额统一使用该行的币种、单位和合并范围。证券标识请保存为文本，以保留前导零。

| 字段 | 类型与口径 |
| --- | --- |
| `entity_id` | 公司或证券文本标识 |
| `period_start`、`period_end` | ISO 日期。季度流量字段须填对应单季度或年初至该期的累计区间 |
| `period_type` | `annual`、`quarterly`、`ytd`。同比仅配对相同类型、区间和合并口径 |
| `published_at`、`available_at` | 公告日期和分析可用日期，按天记录。须满足期初 ≤ 期末 ≤ 公告日 ≤ 可得日 |
| `revision_id` | 源文件提供的修订标识。同期间同口径下每个版本必须唯一 |
| `consolidation` | `consolidated` 或 `parent` |
| `currency` | 三位大写币种代码。不同币种的同比和跨源比较返回口径冲突 |
| `unit` | `unit`、`thousand`、`ten_thousand`、`million`、`hundred_million` |
| `revenue`、`operating_cost`、`total_assets`、`total_liabilities`、`operating_cash_flow`、`net_profit` | 财务输入。列或值缺失会记入质量报告，缺值保留为空 |
| `total_equity`、`current_assets`、`non_current_assets` | 可选校验字段。用于资产负债平衡和资产分项汇总 |

标准化金额用 `DECIMAL(38,12)` 按同币种货币单位保存。整数部分最多 26 位，小数部分最多 12 位。需舍入的金额会被拒绝。原始字节与原单位保留，以便核对元、万元、亿元的倍率。

## 快照与时点

- `--as-of` 是研究可得日，与 `available_at` 比较。查询按这一天可用的最新版本筛选。
- `--retrieved-by` 是本仓库入库截止时间，需要带时区偏移，例如 `2026-12-02T12:00:00+08:00`。省略时使用仓库现有的全部快照。
- `--snapshot <ID>` 可重复使用。查询结果中的 `replay_snapshot_ids` 包括实际使用的可比基期快照，用这些 ID 加原时间条件可以复现查询。
- 相同原文件、来源描述和验证内容重复导入时保留原快照和首次入库时间。新文件或修订内容产生新快照。Phase 0 快照仍使用原有 ID。
- 同一公司、报告区间、报告类型、合并范围和最新可得日下，折算数值或币种冲突时查询会中止并返回冲突位置。相同数值的并列记录按公告日、首次入库时间和快照 ID 确定证据。

## 审计和对账

以下命令假设已激活项目虚拟环境，也可直接调用 `.venv\Scripts\finsight.exe`。

```powershell
finsight warehouse --db data/phase1-demo.duckdb audit <快照ID> --evaluated-on 2025-04-01 --max-age-days 120
finsight warehouse --db data/phase1-demo.duckdb compare --left <快照A> --right <快照B> --entity SYNTHETIC --as-of 2025-04-01
```

审计检查元数据、日期顺序、版本唯一性、币种单位、金额精度和行级血缘。年度或季度跨度异常、关键值缺失及勾稽差异会返回待复核。资产负债和分项检查为精确比较，舍入口径差异由研究员复核。时效阈值由调用方提供。跨来源一致性由双快照对账完成。对外部数据真实性的核验需要把权威来源按相同口径导入后再对账。

## 指标定义与血缘

[版本化注册文件](../packages/finsight_core/financial_registry.json)涵盖 Phase 1 的 9 个来源字段和 4 个派生指标，Phase 3 扩展后共 34 个来源字段和 39 个派生指标。定义记录口径、适用报告类型、单位、公式、输入依赖、来源优先级和缺失值处理。新增来源字段均为可选，详见[分析引擎指南](analysis_engine.md)。

```powershell
finsight registry
finsight registry --search 毛利率
finsight registry --metric revenue_yoy --version 1.0.0
```

指标名称及公式版本写入 `dim_metric`。同一 ID 和版本的内容发生变化时写入会失败。计算使用内置函数和与之对应的指标定义，用户可用 JSON 结果查看实际使用的输入值、单位、来源、快照 ID 与物理行号。Parquet 包含该输出区间的规范化财务事实，区间外的同比基期可从 JSON 血缘与快照找回。
