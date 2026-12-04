---
name: finsight-review
description: 复核 FinSight 研究结论的证据、时点、公式、版本和缺失数据，整理待核验事项。
---

# 研究证据复核

- 从 `audit` 和 `missing` 定位风险，再沿 `claims[].evidence_ids` 追查证据与结果指针。逐项检查截止日、数据环境、统计口径、单位与版本。
- 使用 `finsight report audit --warehouse` 或带原仓库配置的 MCP `audit_report` 从快照独立复算，并核对数字、单位和证据关联。用 `finsight report verify` 检查导出包。文档事实定位到原页，明确来源主张、计算、推断或预测。
- 对异常及经营驱动核对支持与反证。对无法复算、样本不足和未经验证的假设形成清单。

具体的审计状态和核查范围见项目 [报告指南](../../docs/reporting.md)。
