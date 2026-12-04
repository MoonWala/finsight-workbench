---
name: finsight-forecast
description: 对行业需求、财务时序和非金融公司三表做驱动预测及滚动样本外检验。
---

# 预测与回测

- 明确目标指标、历史窗口、决策日、预测期及实际值的版本政策。用 `forecast_series` 运行时序模型，或用 `forecast_warehouse` 生成财务字段朴素基准。
- 使用 `backtest_forecast` 时提供完整修订历史和固定检验窗口，用共同样本比较 MAE、RMSE 和 WAPE，说明真实验证范围。
- 有分部需求假设可用 `forecast_industry`。非金融公司三表使用 `forecast_fundamentals`，逐年披露驱动、可得证据、勾稽和融资缺口。

工具入口和本地配置见项目 [Agent 指南](../../docs/agent.md)。
