---
name: finsight-data-governance
description: 研究输入的日期、版本、单位或质量有疑问时用 FinSight 校验并梳理指标定义。
---

# 数据治理

- 用 `list_data_providers` 查看研究环境，用 `fetch_financials` 和 `validate_dataset` 核对可见版本、合并口径、单位和勾稽结果。
- 用 `get_metric_definition` 查公式、血缘和版本。新增指标草案记录指标标识、定义、公式、频率、单位、数据源、可得日、修订、缺值与分母规则，交由仓库治理流程审查。
- 同一研究使用一致数据环境。记录冲突快照和候选口径；必要时通过批准的快照白名单重跑。
- iTendx 按目录、实际回包、Excel 刷新、本机文件和终端导出分别留存样本与口径。来源重用按实际样本与可得日核验。[公司与行业取数记录](../../docs/data_provider/itendx_research_audit.md)

工具入口和本地配置见项目 [Agent 指南](../../docs/agent.md)。
