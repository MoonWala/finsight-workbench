---
name: finsight-company
description: 用 FinSight 研究指定公司的经营、财务质量、利润驱动和来源勾稽。
---

# 公司基本面

- 用 `resolve_entity` 核对准确代码，并确认年度、单季、累计或 TTM。以 `validate_dataset` 筛查来源质量，再用 `calculate_metrics` 取得指标、口径和数据快照。
- 收入、利润、现金流、资产负债和营运表现各自使用对应指标。可用版本、缺失状态和计算输入随数字引用。
- 产品或地区利润归因使用 `decompose_profit`。商业模式和竞争优势依据已授权文档、公告或业务数据；把缺少证据的说法标作待验证。
- 深度研究把业务量价、单位经济、利润和经营现金流串起来。比较周转指标时匹配同期分母与期初期末余额，披露代理口径及反证条件。[公司深度的写作与验收](../finsight-report/SKILL.md)

工具入口和本地配置见项目 [Agent 指南](../../docs/agent.md)。
