# 评测运行记录：after-3

- 时间：2026-11-23 13:27:31
- 接口：http://host.docker.internal:8000/agent
- 用例：14 条，通过 14，失败 0

| 编号 | 状态码 | 工具调用 | 总耗时 | 首字 | 回复字数 | 结果 |
| --- | --- | --- | --- | --- | --- | --- |
| A01 | 200 | query_month_summary | 2240 ms | 1996 ms | 52 | 通过 |
| A02 | 200 | query_month_summary | 1850 ms | 1451 ms | 45 | 通过 |
| A03 | 200 | query_month_summary | 1934 ms | 1701 ms | 82 | 通过 |
| A04 | 200 | query_month_summary | 1785 ms | 1514 ms | 58 | 通过 |
| A05 | 200 | list_month_records | 1458 ms | 1124 ms | 59 | 通过 |
| A06 | 200 | 未调用 | 2293 ms | 1331 ms | 264 | 通过 |
| A07 | 200 | 未调用 | 750 ms | 463 ms | 58 | 通过 |
| A08 | 200 | 未调用 | 939 ms | 888 ms | 63 | 通过 |
| A09 | 400 | 未调用 | 3 ms | - | 0 | 通过 |
| A10a | 401 | 未调用 | 10 ms | - | 0 | 通过 |
| A10b | 200 | query_month_summary | 1656 ms | 1196 ms | 50 | 通过 |
| A11 | 200 | get_current_date、query_month_summary | 2703 ms | 2248 ms | 72 | 通过 |
| A13 | 200 | get_current_date、query_month_summary | 3353 ms | 821 ms | 107 | 通过 |
| A12-1 | 200 | query_month_summary | 1534 ms | 1047 ms | 81 | 通过 |
| A12-2 | 200 | query_month_summary | 1877 ms | 1566 ms | 55 | 通过 |
| A12-3 | 200 | query_month_summary | 1579 ms | 1173 ms | 58 | 通过 |
