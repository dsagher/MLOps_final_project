# Feature coverage and selection for unemployment forecasting

The project forecasts the monthly U.S. unemployment rate (`LNS14000000`). Of the 318 national series in PostgreSQL, 47 had observations in all 492 training months, including the target. The ARIMAX search started with five labor-market predictors. Three passed the coverage check after lagging and transformation, and the final model used manufacturing employment.

## Coverage and update cadence

The coverage audit counts distinct series with at least one nonmissing observation in `national_results` from **January 1960 through December 2000**.

- **Monthly codes (`M01`–`M12`)** — 134 series. Of these, 47 covered all 492 months and 87 had partial coverage. The unemployment target was complete, leaving 46 other series with full raw monthly coverage.
- **Quarterly codes (`Q01`–`Q04`)** — 33 series with at least one quarterly observation.
- **Annual code (`A01`)** — 66 series with at least one annual observation.
- **No nonmissing training observation at any cadence** — 85 of the 318 cataloged series.

These groups were mutually exclusive in the training data. A monthly code identifies the observation’s reference month. It can appear even when a series has very little history in the training window. For example, all 27 JOLTS series counted above had only a December 2000 value during training, even though JOLTS reports monthly. [Training coverage by series](outputs/eda/training_coverage.csv) · [BLS JOLTS documentation](https://www.bls.gov/opub/hom/jlt/data.htm)

EDA used one row per calendar month and left missing observations blank. The monthly model used `M01`–`M12` observations and did no forward-filling. Adding a quarterly or annual predictor would require aligning its values to the dates they were published and carrying the latest available release forward from those dates. The database snapshot stores reference periods and values, so the two-month lag used here does not reconstruct first-release values or later revisions. [EDA code](eda.py) · [Historical data vintages](https://fred.stlouisfed.org/docs/api/fred/realtime_period.html)

## What qualified a predictor

1. **Labor-market relevance.** The shortlist covered hiring demand, payroll employment, hours worked, and labor force participation. The 46 complete non-target series were an inventory of possibilities. The model comparison evaluated the shortlist below.
2. **Monthly alignment.** Each forecast row for month `t` used the predictor’s value from month `t−2`. November and December 1959 supplied predictor history for the first two training rows.
3. **Complete values after transformation.** A candidate needed a finite value for all 492 training rows after lagging and transformation. Payroll levels used `100 × ln(value)`, which requires positive inputs. Participation remained in percent. The three qualifying columns also passed the completeness check on all 120 test rows. [Feature engineering code](features.py) · [Feature manifest](outputs/features/feature_manifest.json)

## Shortlist decisions

All five candidates are monthly BLS series. Raw coverage counts observations dated within training. Usable coverage counts training rows after the two-month lag and transformation. [BLS CES and CPS cadence](https://www.bls.gov/web/empsit/cesfaq.htm) · [BLS JOLTS cadence](https://www.bls.gov/opub/hom/jlt/data.htm)

- **Total nonfarm employment** (`CES0000000001`, CES) — **492/492 raw, 492/492 usable.** Qualified and was tested.
- **Manufacturing employment** (`CES3000000001`, CES) — **492/492 raw, 492/492 usable.** Qualified and became the final model’s sole external predictor.
- **Civilian labor force participation rate** (`LNS11300000`, CPS) — **492/492 raw, 492/492 usable.** Qualified and was tested alongside each payroll series.
- **Average weekly hours of all private employees** (`CES0500000002`, CES) — **0/492 raw, 0/492 usable.** Its first available value in the development window was March 2006.
- **Total nonfarm job openings** (`JTS000000000000000JOL`, JOLTS) — **1/492 raw, 0/492 usable.** Its December 2000 observation first aligns with the February 2001 forecast row under the two-month lag.

The two payroll predictors were tested separately, with and without participation. Training validation selected ARIMAX(1,1,0) with manufacturing employment alone. [Validation ranking](outputs/modeling/validation_ranking.csv)
