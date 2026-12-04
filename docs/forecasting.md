# 预测与估值指南

在项目目录运行 `finsight forecast --help`。本阶段使用日粒度的可得时间，金额和比例建议以 JSON 字符串传入以保留十进制精度。示例均使用合成数据。

## 时序预测与回测

`series` 接受月度、季度或年度序列。每条观测提供期末、修订 ID、数值、来源定位和可得日。同一期间的历史初值及每次修订各占一条。每个回测起点声明所覆盖的最后一期和实际作出预测的日期。该日期须早于第一个目标期末。训练只使用起点及以前的观察期，并在每期选取预测日已可用的最近版本。季节性按自然月末间隔向前回看。

| 模型 | 预测方式 | 参数 |
| --- | --- | --- |
| `naive` | 沿用最新可用观察值 | 可指定历史窗口 |
| `seasonal_naive` | 取可用历史中与目标期处于同一季节的位置 | 月度默认 12，季度 4，年度 1，可设置显式季节长度 |
| `linear_trend` | 对实际日历期序号做最小二乘线性拟合 | 至少 3 期，可指定历史窗口 |
| `exponential_smoothing` | 从首个可用值开始递推水平，跨期沿用平滑后水平 | 至少 2 期，默认 α = 0.3，有可用值时更新 |

`backtest` 用固定的预测步长逐一检验输入的历史起点。未指定朴素基准时自动纳入。默认 `first_release` 用目标的首发值计分，`latest_as_of` 用评估截止日前可用的最新目标值。评估截止日只用于读取目标答案。训练截至各起点的预测日。结果提供逐模型可评分样本和所有模型都可评分的共同样本，以及每折训练与目标证据。WAPE 为绝对误差和除以实际绝对值和，总分母为零时留空。样本不足或目标缺报的记录单独标记。调整模型参数后可在另一批历史窗口评估，保留调参和评估样本各自的选取记录。

```powershell
$fs = '.\.venv\Scripts\finsight.exe'
& $fs forecast series examples/phase5/series.json
& $fs forecast backtest examples/phase5/backtest.json
```

`warehouse` 可使用既有 DuckDB 的年度或单季度财务原字段。它以基本货币单位输出预测，返回来源行与快照，接受快照白名单和 UTC 入库时点上限。回测使用包含历史全版本的 JSON。仓库当前视图每期只提供所选版本，无法重建完整的首发和修订序列。

```powershell
$db = 'data/phase5-demo.duckdb'
& $fs warehouse --db $db ingest examples/phase3/financials.csv --data-kind test --origin 'Phase 5 synthetic warehouse replay'
& $fs forecast warehouse --db $db --entity A --metric revenue --origin 2024-12-31 --as-of 2025-04-02
```

## 驱动预测

`industry` 使用目标群体数、渗透率、频次和价格估算分部需求及金额，逐年汇总互斥分部。每年都要显式给出假设。行业输入及输出包含计量范围、来源和研究截止日。

`operations` 以平衡的期初资产负债表为起点，在非金融公司的简化模型中用销量和价格推导收入，用销量和单位成本推导营业成本。现金经营费用由营收比例给出。应收、存货和应付分别按收入或成本及周转天数计算，使用所在日历年天数。模型计入折旧、按年初债务计算的利息、正税基上的税、资本支出、借款、发行权益和分红，逐年滚动资产负债表及现金流。其他资产和负债在预测期内按期初值持平。遇到现金缺口时返回该期余额和缺口，并停止滚动，追加融资由用户作为情景假设录入后复算。报表勾稽差额随输出保留，循环小数可能产生十进制精度范围内的尾差。

```powershell
& $fs forecast industry examples/phase5/industry.json
& $fs forecast operations examples/phase5/operations.json
```

## 估值与情景

`dcf` 支持直接 FCFF 序列、给定基础 FCFF 和增长率、以及链接三表预测。以期末折现，终值取末年稳定 FCFF × (1 + 永续增速) ÷ (WACC − 永续增速)，企业价值扣除输入的净债务得到股权价值。要求末年稳定 FCFF 为正且 WACC 大于永续增速。采用三表预测且估值日落在首个预测年度时，必须单独提供当年剩余 FCFF；首期折现按剩余天数计算，稳定终值按全年运行水平计算。终值现值占比达阈值时标记集中度。敏感性网格逐格重算，并标记无效参数组合。

`scenarios` 可以批量计算同一主体、日期和金额口径下的多个情景。示例提供 low、base、high 三套配置。可在三表输入修改销量、价格、成本率或资本开支比例，在估值输入修改折现率和长期增速。可比估值使用通过口径与可得性检查的样本中位数，支持 PE、PB、PS 和 EV/EBITDA。估值倍数沿用用户定义的同期截面、分母与币种。负利润样本的 PE 被排除。FCFF DCF 适用于非金融公司。

```powershell
& $fs forecast dcf examples/phase5/dcf.json
& $fs forecast scenarios examples/phase5/scenarios.json
& $fs forecast comparables examples/phase5/comparables.json
```

## 冻结预期与偏差

`record` 将各来源的预期、修订和实际值连同可得日期追加到 DuckDB，重复导入完全相同的版本可重放。每个实际版本申明首发日。`surprise` 按主体、指标、期间、单位、统计口径和来源匹配。使用截止日可见的最近实际版本和首发日前可得的最后一个预期版本。发布日期当天或更晚的预测单独列出。相对偏差的分母是预期的绝对值。分母低于指定阈值时只报告绝对偏差。来源性质按输入声明，分为内部模型、分析师和经核验的一致预期。

```powershell
& $fs forecast record --db $db examples/phase5/expectations.json
& $fs forecast surprise --db $db examples/phase5/surprise.json
```
