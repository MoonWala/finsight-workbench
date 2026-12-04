# 通达信 iTendx 取数与接入

[English](itendx_research_audit.en.md)

FinSight 0.2 的通达信接入路径是**授权快照导入**。从终端或 Excel 插件导出数据，按 FinSight 字段整理为 UTF-8 CSV 或 XLSX，再导入财务仓库。公告、年报及研报 PDF 按文档导入并保留原页。其他金融终端的授权导出也可以按相同格式导入。

## 数据入口

| 入口 | 可以获取或核对什么 | FinSight 0.2 使用方式 |
| --- | --- | --- |
| iTendx 终端界面 | F9、股票浏览器、财务报表和附注用于核对财务、分部和同业。行业专题、数据发现和研报纵览可用于寻找行业数据及出处 | 终端允许导出时，整理年度、单季或累计财务表。PDF 单独入库，行业数据可填入结构化模型 |
| iTendx Excel 插件 | 查看函数目录和模板，在授权账户下刷新工作簿 | 先刷新并核对样本值，再保存数值版。插件公式由 Excel 求值后，FinSight 导入保存后的表格 |
| TQ 本地 HTTP / Python SDK | 官方 TdxQuant 提供证券资料、行情及专业财务查询。部分数据需要先在终端下载 | 用已知证券测试所需字段和实际返回条数，验证后另行导出和映射。工作台的原生 TQ 直连仍待集成 |
| 本机数据文件 | 在许可范围内读取已下载的日线或专业财务文件，核对单位、复权、时点和覆盖 | 发布版的财务导入使用外部转换后的标准表格。终端二进制文件需要先行转换 |
| TdxAiData 后台 API | 通达信提供独立的 Python 数据服务，后台模式使用数据服务 Key | 供应商权限和响应字段需要独立验证。发布版尚待集成该适配器 |
| 通达信远程 MCP | 获授权后按供应商工具清单确认覆盖 | 发布版提供 **FinSight 自己的本地 MCP**，供 Agent 查询已入库的数据 |

供应商资料见 [iTendx 产品功能](https://www.tdx.com.cn/content/itrend.html?v=1)、[F9 与 Excel 模板](https://www.tdx.com.cn/article/itendx_1_30.html)、[TQ 策略管理器](https://www.tdx.com.cn/article/itendx_1_43.html)、[TdxQuant 专业财务查询](https://help.tdx.com.cn/quant/docs/markdown/TdxQuant.md/mindoc-1h10m001ic888.html) 和 [TdxAiData](https://help.tdx.com.cn/quant/docs/markdown/mindoc-1hjbgqpdhv114.html)。

## 从导出到研究

1. 先选主体和报告期，导出少量数据，与正式披露核对币种、单位、报告期类型、合并范围和公告日期。可用字段以实际回包或导出样本为准。
2. 以[合成样例的表头](../../examples/phase3/financials.csv)为模板。保留 `entity_id`、`period_start`、`period_end`、`period_type`、`published_at`、`available_at`、`revision_id`、`currency`、`unit` 和 `consolidation`。用 `YYYY-MM-DD` 表示 CSV 日期。分别标记累计值和单季值，缺失值留空。
3. 在工作台的「数据中心 → 财务数据导入」上传，填写来源和工作表名。也可以使用下方命令。年报及公告 PDF 可作为文档单独入库，保留发布机构、披露日和来源。
4. 确定研究截止日，检查快照审计及财务预览。`available_at` 用于筛选当时已可取得的数据，报告期和公告日分别保留。同一主体、期间、口径的修订记录须可区分。

```powershell
$fs = '.\.venv\Scripts\finsight.exe'
& $fs warehouse --db data/research-real.duckdb ingest .\financials.xlsx --sheet Statements --data-kind real --origin 'iTendx authorised export'
& $fs warehouse --db data/research-real.duckdb query --entity 300750.SZ --end 2025-12-31 --as-of 2026-04-30
```

示例使用自备的 `financials.xlsx`。用导出文件实际采用的主体 ID 和工作表名替换参数。使用 CSV 时省略 `--sheet`。来源发生冲突时，保留候选快照和选取理由，并在报告中记录采用的版本。

## 已验证的范围

2026 年 12 月 2 日的单机验证取得过部分证券基础信息与行情快照字段，也读取了一个证券的本机日线。专业财务查询未取得可入库数据，接口曾返回缺参或策略未运行等状态。Excel 函数目录已核对，实刷数据及远程 MCP 工具范围仍待验证。公开演示以年报、公告和公开行业统计为来源。[报告与公开底稿](../phase7_research_revision.md)
