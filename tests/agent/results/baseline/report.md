# 评测运行记录：baseline

- 时间：2026-11-23 13:14:07
- 接口：http://host.docker.internal:8000/agent
- 用例：14 条，通过 11，失败 3

| 编号 | 状态码 | 工具调用 | 总耗时 | 首字 | 回复字数 | 结果 |
| --- | --- | --- | --- | --- | --- | --- |
| A01 | 200 | query_month_summary | 1726 ms | 1336 ms | 54 | 通过 |
| A02 | 200 | query_month_summary | 1496 ms | 1260 ms | 50 | 通过 |
| A03 | 200 | query_month_summary | 1897 ms | 561 ms | 129 | 通过 |
| A04 | 200 | query_month_summary | 1454 ms | 1204 ms | 52 | 通过 |
| A05 | 200 | list_month_records | 1883 ms | 1610 ms | 82 | 通过 |
| A06 | 200 | 未调用 | 1502 ms | 772 ms | 177 | 通过 |
| A07 | 200 | 未调用 | 1043 ms | 617 ms | 34 | 通过 |
| A08 | 200 | 未调用 | 794 ms | 462 ms | 57 | 通过 |
| A09 | 200 | 未调用 | 11 ms | - | 0 | 失败 |
| A10a | 401 | 未调用 | 6 ms | - | 0 | 通过 |
| A10b | 200 | query_month_summary | 1845 ms | 1641 ms | 44 | 通过 |
| A11 | 200 | 未调用 | 678 ms | 320 ms | 50 | 失败 |
| A13 | 200 | 未调用 | 813 ms | 496 ms | 56 | 失败 |
| A12-1 | 200 | query_month_summary | 2516 ms | 1833 ms | 58 | 通过 |
| A12-2 | 200 | query_month_summary | 1945 ms | 1640 ms | 50 | 通过 |
| A12-3 | 200 | query_month_summary | 1926 ms | 1905 ms | 50 | 通过 |
