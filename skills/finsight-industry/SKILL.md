---
name: finsight-industry
description: 用 FinSight 建立行业框架，测算市场规模、供需与集中度，并梳理行业证据。
---

# 行业研究

- 用 `industry_framework` 读取行业插件及指标来源要求。阐明市场边界、地理、口径、单位和截止日。
- 输入已有的需求或分部数据给 `estimate_market_size`。供需和集中度分别用 `analyze_supply_demand` 和 `analyze_concentration`。
- 用 `search_documents` 核对披露期和出处，表格候选需看原页。方法卡用于构建假设和数据要求。缺少原始行业统计时，保留数据缺口及影响。
- 行业深度研究分别对账产、销、库存和终端需求，再用同窗配对数据拆数量、结构及单位用量。只有情景参数时，标注假设和可用于反证的后续数据。[行业深度的写作与验收](../finsight-report/SKILL.md)

工具入口和本地配置见项目 [Agent 指南](../../docs/agent.md)。
