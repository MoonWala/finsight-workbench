# TongdaXin iTendx data acquisition

[简体中文](itendx_research_audit.md)

FinSight 0.2 integrates TongdaXin data through **authorised file snapshots**. Export approved data from the terminal or Excel add-in, map it to FinSight's UTF-8 CSV or XLSX schema, and import it to the financial warehouse. Ingest annual reports, exchange announcements and broker research as PDFs to retain page-level evidence. The same file workflow applies to exports from other licensed terminals.

## Data channels

| Channel | What to look for | FinSight 0.2 workflow |
| --- | --- | --- |
| iTendx terminal | Use F9, the stock browser, financial statements and notes to check disclosures, segments and peers. Industry views, data discovery and research browsing can help locate sources | Import annual, single-quarter or year-to-date financials when terminal export is permitted. Use PDFs as evidence and industry observations in structured model inputs |
| iTendx Excel add-in | Inspect functions and templates and refresh the workbook under an authorised account | Verify a sample and save the resolved values. Excel evaluates the add-in formulas before FinSight imports the table |
| TQ local HTTP / Python SDK | TdxQuant documents instrument metadata, market data and specialised financial queries. Some data must first be downloaded in the terminal | Test an instrument, fields and actual observation counts before exporting and mapping results. A native TQ connector for the Workbench is pending |
| Locally downloaded files | Check the scope, timestamps, units and adjustment basis of daily bars or specialised financial files under the terminal licence | Use an external converter to prepare supported financial tables before import |
| TdxAiData backend API | This Python data service uses a separate service key for backend access | Verify entitlements and returned fields separately. A built-in adapter is pending |
| TongdaXin remote MCP | Inspect the vendor's authorised tool list to determine coverage | FinSight ships **its own local MCP server**, which exposes research tools and imported data to an agent |

Vendor references include the [iTendx product overview](https://www.tdx.com.cn/content/itrend.html?v=1), [F9 and Excel templates](https://www.tdx.com.cn/article/itendx_1_30.html), [TQ strategy manager](https://www.tdx.com.cn/article/itendx_1_43.html), [TdxQuant financial data](https://help.tdx.com.cn/quant/docs/markdown/TdxQuant.md/mindoc-1h10m001ic888.html), and [TdxAiData](https://help.tdx.com.cn/quant/docs/markdown/mindoc-1hjbgqpdhv114.html).

## From export to research

1. Export a small issuer and period sample. Reconcile currency, scale, period type, consolidation and publication date with the issuer's filing. Verify that the export or response contains usable observations for the required fields.
2. Use the [synthetic CSV header](../../examples/phase3/financials.csv) to map the export. Retain `entity_id`, `period_start`, `period_end`, `period_type`, `published_at`, `available_at`, `revision_id`, `currency`, `unit` and `consolidation`. Use `YYYY-MM-DD` for CSV dates. Label year-to-date and single-quarter observations separately. Leave missing values blank.
3. In the Workbench, go to **Data Center → Import Financials** and enter an origin and, for XLSX, the worksheet as needed. Alternatively, use the CLI below. Ingest downloaded filings as PDF documents with their publisher, publication date and origin.
4. Choose a research cutoff and inspect the snapshot audit and financial preview. `available_at` determines which observations were available by the cutoff. Period ends and announcement dates remain separate. Multiple revisions of a period should remain identifiable.

```powershell
$fs = '.\.venv\Scripts\finsight.exe'
& $fs warehouse --db data/research-real.duckdb ingest .\financials.xlsx --sheet Statements --data-kind real --origin 'iTendx authorised export'
& $fs warehouse --db data/research-real.duckdb query --entity 300750.SZ --end 2025-12-31 --as-of 2026-04-30
```

The example uses a user-supplied `financials.xlsx`. Substitute the exact worksheet and entity ID in your export. Omit `--sheet` for CSV. When authorised sources disagree, preserve the candidate snapshots and document the basis for the chosen version.

## Verification coverage

A single-machine check on December 2, 2026 obtained a subset of instrument and snapshot fields and parsed one instrument's local daily file. Specialised financial requests yielded no usable records and reported issues such as a missing parameter or an inactive strategy. Excel function listings were inspected. Live workbook refresh and the remote MCP tool list remain unverified. The public examples use issuer filings and public industry statistics. [Reports and data ledger](../phase7_research_revision.md)
