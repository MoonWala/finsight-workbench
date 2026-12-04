# 研报知识库与行业框架

## 导入与追溯

```powershell
python -m pip install -e '.[knowledge]'
$fs = '.\.venv\Scripts\finsight.exe'
$db = 'data/phase2-knowledge.duckdb'
& $fs knowledge ingest --db $db 'data/phase2-sources/byd-sales-202608.pdf' --title '比亚迪2026年8月产销快报' --publisher '比亚迪' --published-on 2026-09-02 --origin 'https://static.cninfo.com.cn/finalpage/2026-09-02/1225541694.PDF' --source-type issuer_disclosure --industry automotive --report-type monthly_sales --data-kind real
& $fs knowledge list --db $db
& $fs knowledge search --db $db 新能源汽车 --as-of 2026-12-02 --kind table --source-type issuer_disclosure
```

`knowledge page --db <库> <文档ID> --page <物理页>` 返回该页的完整解析结果和尺寸。用文档 ID、物理页码和区块坐标回查本地 PDF。物理页从 1 开始。坐标为 PDF 点，原点位于页面左上角，格式为 `[x0, top, x1, bottom]`。文件中印刷的页码可能与物理页不同。

导入时提供经核对的书目信息。解析器也返回封面标题、日期和分析师候选，可供人工对照。多栏、带合并单元格的报表、跨页表和图形中的数值需要对照原页。默认使用线框识别，`--aligned-tables` 尝试额外识别依赖文本对齐的表格，可能把图形误判为表格。一个文档哈希在同一库内使用一个已记录的解析配置。只有图像而无可提取文字的页面会标记状态并保留定位。

研究证据查询按所填发布日期限制检索，基于 Unicode 归一化与词项匹配。引用时请核对发布日期与样本覆盖。预测字样或预测年份被标为 `forecast_candidate`，其余标为 `unverified`。通过来源类别可限定公告、官方统计或研报。具体事实和数值需对照原始披露，文档检索结果不会入财务事实表。

## 方法与行业插件

```powershell
& $fs knowledge methods --industry gaming --search SLG
& $fs knowledge draft --db $db <研报文档ID>
& $fs knowledge pack 光伏
& $fs knowledge pack
```

方法卡列出研究问题、方法、指标、图表、证据要求、口径限制及参考页。自动草稿以命中术语为线索，返回可追溯的页码和坐标，用于人工复核。通用框架覆盖研究问题、披露事实及基础财务。命中行业别名时，返回对应的专用配置。

| 插件 | 研究重点 | 常用证据 |
| --- | --- | --- |
| 汽车 | 分渠道销量、区域和车型、ASP、单车利润 | 车企产销快报、行业及出口统计 |
| 游戏 | 品类、产品生命周期、留存、流水和买量成本 | 产品运营数据、公司披露、同口径市场估计 |
| 新能源 | 装机、有效产能、库存、开工和价格 | 主管部门装机统计、项目公告、授权行业数据 |
| 通用 | 研究边界、基础财务、证据与反证 | 发行人披露和官方统计 |

原始样本留在本地数据目录。包中只包含研究方法摘要、插件定义和来源链接。
