# Phase 4 异常识别与价值洞察

## 运行

```powershell
$fs = '.\.venv\Scripts\finsight.exe'
& $fs anomalies screen examples/phase4/screen.json --save-db data/phase4-demo.duckdb
& $fs anomalies get --db data/phase4-demo.duckdb <运行ID>
& $fs anomalies warehouse --db data/phase3-demo.duckdb --entity A --industry automotive --period annual --end 2024-12-31 --as-of 2025-04-30 --rule FIN001
```

结构化输入以 `target_period` 和 `as_of` 定义分析时点。每个观测需提供指标、单位、数值与证据来源，真实数据和合成样本明确标注 `data_kind`。季度序列按月末和三个月步长对齐，年报按同一月末对齐。连续规则和 CUSUM 的近期窗口按日历定位，缺一期间时回报资料不足。同比基期向前 12 个月，环比使用相邻期间。不同报表期间或单位会显式隔离。

财务库入口沿用 `--snapshot`、`--retrieved-by`、报表口径与披露时点。可用 `--series inventory_days --min-movement 8` 加入库存天数检测。传入 `--cusum-span 3` 评估最近 3 期同向偏离。行业、同业和预期差可以用结构化 JSON 直接提供，以保留供应商统计口径和冻结版本。

## 检测口径

| 检测 | 计算与隔离 |
| --- | --- |
| 多指标规则 | 30 条财务、行业及估值规则。各展项记录变换方式、阈值、触发结果及证据。正基数才计算同比 |
| 时间序列 | 用目标期之前的历史中位数和 MAD。MAD 为零时回退至 IQR，两个尺度都为零时使用最小偏移量拦截微小变化。可按同月或同季度对照 |
| 横截面 | 稳健同业分布。排除自身、口径不符、不同期间、证据晚于截止日的样本，样本不足单列 |
| 结构变化 | 固定历史基准、双向 CUSUM 与同方向持续偏移门槛，减少单期跳点触发结构告警 |
| 预期差 | 预期须早于首次实际披露冻结，使用同单位比较，同时报告绝对和适用时的相对差异。预期接近零时仅使用绝对门槛 |
| 数据质量 | 缺乏来源、时间未到、源值被标记、报表勾稽或期间审计问题会隔离相应点。资料不足和质量隔离有独立诊断 |

规则阈值、最小绝对偏移量和窗口是可复核的初始筛查口径。结构化面板的阈值可按指标配置。行业规则所需的需求、价格、产能、库存或估值输入需与来源定义一致。复核阶段可补齐公布后证据。

## 竞争性解释和价值筛查

每个触发事件输出两项候选解释、各自的待查事项及潜在反证。复核输入使用 `event_id`、`reviewed_as_of`、`data_kind` 和 `findings`。每条材料注明对应的 `question_id`、`addresses`、`assessment`、发现说明及证据。运行 `finsight anomalies review <报告JSON> <复核JSON>` 后，程序按解释归档支持与反证，列出未覆盖的事项。两类材料可同时保留，互有冲突时显示混合证据。

相对价值筛查用 `value_dimensions` 对已核对的同业分位加权。各维度明确高值或低值方向，样本不足显示覆盖率，权重覆盖不全时不给总分。相对筛查分数与异常严重度独立，结论仍需结合经营、风险和估值证据解释。

用于接入的 JSON 结构可从 [合成筛查案例](../examples/phase4/screen.json)及 [可复现基准脚本](../scripts/verify_phase4.py)读取。脚本同时给出了横截面、预期差和价值筛查的输入模板。
