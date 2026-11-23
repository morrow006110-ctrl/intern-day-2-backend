# 评测运行记录：after

- 时间：2026-11-23 13:26:17
- 接口：http://host.docker.internal:8000/agent
- 用例：14 条，通过 14，失败 0

| 编号 | 状态码 | 工具调用 | 总耗时 | 首字 | 回复字数 | 结果 |
| --- | --- | --- | --- | --- | --- | --- |
| A01 | 200 | query_month_summary | 1586 ms | 1334 ms | 54 | 通过 |
| A02 | 200 | query_month_summary | 1969 ms | 1777 ms | 46 | 通过 |
| A03 | 200 | query_month_summary | 1888 ms | 1579 ms | 79 | 通过 |
| A04 | 200 | query_month_summary | 1525 ms | 1112 ms | 61 | 通过 |
| A05 | 200 | list_month_records | 1819 ms | 1482 ms | 85 | 通过 |
| A06 | 200 | 未调用 | 1894 ms | 1094 ms | 226 | 通过 |
| A07 | 200 | 未调用 | 1471 ms | 844 ms | 90 | 通过 |
| A08 | 200 | 未调用 | 1212 ms | 865 ms | 88 | 通过 |
| A09 | 400 | 未调用 | 3 ms | - | 0 | 通过 |
| A10a | 401 | 未调用 | 7 ms | - | 0 | 通过 |
| A10b | 200 | query_month_summary | 1458 ms | 1230 ms | 49 | 通过 |
| A11 | 200 | get_current_date、query_month_summary | 2840 ms | 2445 ms | 56 | 通过 |
| A13 | 200 | get_current_date、query_month_summary | 2775 ms | 2427 ms | 76 | 通过 |
| A12-1 | 200 | query_month_summary | 1534 ms | 1269 ms | 56 | 通过 |
| A12-2 | 200 | query_month_summary | 1795 ms | 1546 ms | 62 | 通过 |
| A12-3 | 200 | query_month_summary | 1744 ms | 1487 ms | 59 | 通过 |
