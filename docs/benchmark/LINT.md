# Standalone lint benchmark

Engine revision `c0a27bd`. Default lint rules on synthetic Sales workbooks. These cases measure known regressions and controls, not general accuracy.

| Engine | Rule | Correct | Recall | Precision | False alarm rate | Undecided |
|---|---|---|---|---|---|---|
| Python | All | 78.9% (30/38) | 77.8% (21/27) | 91.3% (21/23) | 18.2% (2/11) | 0.0% (0/38) |
| Python | ERR001 | 72.2% (13/18) | 69.2% (9/13) | 90.0% (9/10) | 20.0% (1/5) | 0.0% (0/18) |
| Python | ERR002 | 85.0% (17/20) | 85.7% (12/14) | 92.3% (12/13) | 16.7% (1/6) | 0.0% (0/20) |
| JavaScript | All | 78.9% (30/38) | 77.8% (21/27) | 91.3% (21/23) | 18.2% (2/11) | 0.0% (0/38) |
| JavaScript | ERR001 | 72.2% (13/18) | 69.2% (9/13) | 90.0% (9/10) | 20.0% (1/5) | 0.0% (0/18) |
| JavaScript | ERR002 | 85.0% (17/20) | 85.7% (12/14) | 92.3% (12/13) | 16.7% (1/6) | 0.0% (0/20) |

## Incorrect or undecided cases

- `lookup-grouped` — miss (Python, JavaScript)
- `lookup-unary` — miss (Python, JavaScript)
- `lookup-nested` — miss (Python, JavaScript)
- `lookup-offset` — false alarm (Python, JavaScript)
- `sales-offset` — miss (Python, JavaScript)
- `total-factor` — false alarm (Python, JavaScript)
- `subtotal-split` — miss (Python, JavaScript)
- `subtotal-currency` — miss (Python, JavaScript)
