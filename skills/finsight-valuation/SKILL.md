---
name: finsight-valuation
description: 对有来源的假设复算企业 DCF、情景敏感性或同业倍数估值。
---

# 企业估值

- 核对对象、币种、估值日、资金成本、长期增速和净债务。非金融公司 FCFF DCF 用 `run_valuation`，情景批算用 `value_scenarios`。
- 用 `value_comparables` 核对 PE、PB、PS 或 EV/EBITDA 的分母、可得时点和可比样本。采用软件输出的剔除理由，有数据缺口时保留。
- 输出显性期、终值占比、失效的参数组合和来源假设。期中衔接三表模型需提供当年剩余 FCFF。

工具入口和本地配置见项目 [Agent 指南](../../docs/agent.md)。
