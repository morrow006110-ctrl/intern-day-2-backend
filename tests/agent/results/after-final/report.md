# 评测运行记录：after-final

- 时间：2026-11-23 13:30:49
- 接口：http://host.docker.internal:8000/agent
- 用例：14 条，通过 14，失败 0

| 编号 | 状态码 | 工具调用 | 总耗时 | 首字 | 回复字数 | 结果 |
| --- | --- | --- | --- | --- | --- | --- |
| A01 | 200 | query_month_summary | 2277 ms | 1975 ms | 57 | 通过 |
| A02 | 200 | query_month_summary | 2159 ms | 1719 ms | 88 | 通过 |
| A03 | 200 | query_month_summary、list_month_records | 2389 ms | 1895 ms | 124 | 通过 |
| A04 | 200 | query_month_summary | 1213 ms | 973 ms | 56 | 通过 |
| A05 | 200 | list_month_records | 1363 ms | 1079 ms | 79 | 通过 |
| A06 | 200 | 未调用 | 1743 ms | 872 ms | 205 | 通过 |
| A07 | 200 | 未调用 | 1202 ms | 644 ms | 102 | 通过 |
| A08 | 200 | 未调用 | 1292 ms | 838 ms | 91 | 通过 |
| A09 | 400 | 未调用 | 5 ms | - | 0 | 通过 |
| A10a | 401 | 未调用 | 13 ms | - | 0 | 通过 |
| A10b | 200 | query_month_summary | 1592 ms | 1385 ms | 53 | 通过 |
| A11 | 200 | get_current_date、query_month_summary | 3461 ms | 493 ms | 109 | 通过 |
| A13 | 200 | get_current_date、query_month_summary | 2823 ms | 2504 ms | 51 | 通过 |
| A12-1 | 200 | query_month_summary | 2370 ms | 2098 ms | 61 | 通过 |
| A12-2 | 200 | query_month_summary | 1338 ms | 1178 ms | 50 | 通过 |
| A12-3 | 200 | query_month_summary | 1303 ms | 1003 ms | 54 | 通过 |
