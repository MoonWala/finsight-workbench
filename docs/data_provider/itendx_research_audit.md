# iTendx 取数核验手册

| 入口 | 如何核验 |
| --- | --- |
| TQ HTTP 与官方 Python SDK | 用一个已知证券代码查名称、报告期、公告日和约定的财务字段。只有成功回包、有效值和口径核对齐备时才入库 |
| F9、F10、股票浏览器、财务纵比 | 核对三张表、主营构成、账龄和可比期间，保留公告出处和工作簿版本 |
| Excel 插件 | 分别确认函数目录、实际刷新、可导出字段、账号权限、历史范围 |
| 本机日线与财务文件 | 验证主体、行情复权、时间窗口和文件格式，保留原始文件定位 |
| EDB、数据发现与研报 | 核对单位、统计范围、原始发布机构、披露日和许可，记录转引关系 |

FinSight 可导入已取得授权的 CSV、XLSX 与 PDF 快照。实时财务的数据范围取决于账户授权、终端配置和可用回包。

[通达信研究终端](https://www.tdx.com.cn/content/itrend.html?v=1) · [股票浏览器与 Excel](https://www.tdx.com.cn/article/itendx_1_43.html) · [TQ HTTP 接口](https://help.tdx.com.cn/quant/docs/markdown/mindoc-1hdhbmi50d038.html)
