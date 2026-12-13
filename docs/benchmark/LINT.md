# Standalone lint benchmark

Engine revision `72bd84c`. Default lint rules on synthetic Sales workbooks. These cases measure known regressions and controls, not general accuracy.

| Engine | Rule | Correct | Recall | Precision | False alarm rate | Undecided |
|---|---|---|---|---|---|---|
| Python | All | 100.0% (38/38) | 100.0% (27/27) | 100.0% (27/27) | 0.0% (0/11) | 0.0% (0/38) |
| Python | ERR001 | 100.0% (18/18) | 100.0% (13/13) | 100.0% (13/13) | 0.0% (0/5) | 0.0% (0/18) |
| Python | ERR002 | 100.0% (20/20) | 100.0% (14/14) | 100.0% (14/14) | 0.0% (0/6) | 0.0% (0/20) |
| JavaScript | All | 100.0% (38/38) | 100.0% (27/27) | 100.0% (27/27) | 0.0% (0/11) | 0.0% (0/38) |
| JavaScript | ERR001 | 100.0% (18/18) | 100.0% (13/13) | 100.0% (13/13) | 0.0% (0/5) | 0.0% (0/18) |
| JavaScript | ERR002 | 100.0% (20/20) | 100.0% (14/14) | 100.0% (14/14) | 0.0% (0/6) | 0.0% (0/20) |

## Incorrect or undecided cases

None.
