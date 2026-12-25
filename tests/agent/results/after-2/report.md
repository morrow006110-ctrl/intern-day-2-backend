# 评测运行记录：after-2

- 时间：2026-11-23 13:26:55
- 接口：http://host.docker.internal:8000/agent
- 用例：14 条，通过 14，失败 0

| 编号 | 状态码 | 工具调用 | 总耗时 | 首字 | 回复字数 | 结果 |
| --- | --- | --- | --- | --- | --- | --- |
| A01 | 200 | query_month_summary | 2165 ms | 1818 ms | 52 | 通过 |
| A02 | 200 | query_month_summary | 1678 ms | 1409 ms | 56 | 通过 |
| A03 | 200 | query_month_summary | 1773 ms | 1345 ms | 97 | 通过 |
| A04 | 200 | query_month_summary | 1863 ms | 1557 ms | 58 | 通过 |
| A05 | 200 | list_month_records | 2028 ms | 1654 ms | 104 | 通过 |
| A06 | 200 | 未调用 | 1584 ms | 734 ms | 184 | 通过 |
| A07 | 200 | 未调用 | 1471 ms | 920 ms | 95 | 通过 |
| A08 | 200 | 未调用 | 1287 ms | 862 ms | 85 | 通过 |
| A09 | 400 | 未调用 | 2 ms | - | 0 | 通过 |
| A10a | 401 | 未调用 | 6 ms | - | 0 | 通过 |
| A10b | 200 | query_month_summary | 1514 ms | 1349 ms | 52 | 通过 |
| A11 | 200 | get_current_date、query_month_summary | 1714 ms | 1446 ms | 60 | 通过 |
| A13 | 200 | get_current_date、query_month_summary | 2301 ms | 2066 ms | 52 | 通过 |
| A12-1 | 200 | query_month_summary | 1418 ms | 1116 ms | 73 | 通过 |
| A12-2 | 200 | query_month_summary | 1267 ms | 1047 ms | 61 | 通过 |
| A12-3 | 200 | query_month_summary | 1714 ms | 1503 ms | 67 | 通过 |
