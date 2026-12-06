# Sample report

The report `attestory demo` writes: a forecast whose total, `=SUM(B2:B3)`,
was replaced by the number it showed.

**Outcome: FAIL** · `Q4_Forecast_after.xlsx`, compared with
`Q4_Forecast_before.xlsx`

## Formula replaced by a typed value

- **Cell:** `Revenue!B4`
- **Before:** `=SUM(B2:B3)`
- **After:** `412,000` (typed number)

Cell B4 on the Revenue sheet used to calculate its value with =SUM(B2:B3). It
now holds the fixed value 412,000, so it won't update when its inputs change,
even if the number looks right today.

*What to do:* put the formula back, or confirm with the workbook's owner that
a fixed value is intended.

[Open the standalone HTML report](sample_report.html), or make your own with
`attestory demo`.
