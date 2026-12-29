# ARGOS fixed disclosure validation cohort

Purpose: demonstrate completeness and correctness against the source, not make
one issuer's data appear correct. No issuer-specific conditions in production
parsers. Issuer names are test/verification identifiers only.

## Fixed reference periods

Use the FY2025 public report, its publication date, and the same as-of
2026-12-29 for comparisons. Debt-event tests use the event publication date and
an earlier as-of to test absence of look-ahead. For each review, preserve the
receipt, source location, currency, accounting scope, reporting period and
expected value; classify unavailable data rather than treating it as zero.

| Issuer | Mandatory validation | Current evidence / fixture coverage |
|---|---|---|
| 엔켐 | CB terms, corrections, principal, payment obligations, event time, no double count | Existing debt intelligence, credit event, liquidity and as-of fixtures; public CB original/correction [source](https://kind.krx.co.kr/external/2025/12/26/000853/20251226003798/11324.htm). Exact live period revalidation pending. |
| 롯데케미칼 | Multi-dimensional segment/region XBRL, subsidiary and elimination, capacity/site, R&D scope | Existing source-shape regressions in test_parser_portability.py. Live full source reconciliation pending. |
| 삼성전자 | Multi-business sales, personnel, executive compensation, units, high-volume patent pagination | Existing chart scale and personnel tests; patent partial coverage tests. Full live source reconciliation pending. |
| 코오롱티슈진 | OFS-only wording, KRW/USD separation, combined R&D cell, geographic note, contract staff, outsourced production | [FY2025 source](https://kind.krx.co.kr/external/2026/03/18/001919/20260318008780/11011.htm); test_generalized_disclosures.py and test_executive_ui.mjs. Targeted live source audit performed before patch; post-patch live check required. |
| KB금융 | Banking income labels, asset/liability presentation, industry-specific non-applicability | [FY2025 meeting filing](https://kind.krx.co.kr/external/2026/03/06/001403/20260306003145/00591.htm); no issuer-complete test yet. Do not infer manufacturing ratios from financial institution statements. |
| 퓨릿 | OFS-only, annual periods, absence variants, source-versus-scope | [FY2025 source](https://kind.krx.co.kr/external/2026/03/12/000930/20260312002544/11011.htm); scope/annual recovery fixtures. Actual all-field live check pending. |
| 재원산업 | Unlisted audit report, consolidated/separate, no invented quarterly data or market figures | Existing independent unlisted annual audit fixtures; exact on-source live check pending. |
| SK하이닉스 | DART-verified applicant names, aliases, zero-vs-unverified, IPC, large partial results | [FY2025 source](https://kind.krx.co.kr/external/2026/03/17/000735/20260317002879/11011.htm) states total IP rights, not same as patent searches; mocked official profile and patent response fixtures. Actual KIPRIS result pending. |

## Release check

1. Run Python and JS regression tests, including false-zero and currency
   isolation cases, as well as existing scope, persistence, and search tests.
2. Re-run the cohort with identical dates, collect original documents, record
   verified/missed/incorrect/ambiguous/not-applicable counts per menu and
   period. For coverage, denominator is verifiable *expected fields*, not
   overall chart count. Never mark a fixture as live validation.
3. Compare results before/after. Reject unsupported conversions; no valuation,
   headcount, technical signal or debt payment inference from missing values.
4. Verify both themes, slow jobs and stale responses; use cached sources when
   available. A missed source is a documented blocker, not a pass.
5. Deploy only after regression checks; record remaining live-source limitations.


## Reproducible source-value audit (2026-12-29 extension)

- `cohort_expected.json`: fixed reference metrics from identified official
  filings (rounded sources have an explicit absolute tolerance). The
  unlisted issuer's 2025 audit accession numbers are identified; secondary
  reference figures are explicitly provisional until originals are inspected.
- `test_cohort_source_validation.py`: source-value fixtures for USD with
  disclosed KRW equivalents/rates, bank income statement totals, merged
  amount/total cells, separate statements, credit events and storage/as-of.
- `scripts/cohort_audit.py --db <snapshot> --as-of 2026-12-29`: read-only
  comparisons against collected facts and credit records; reports values,
  receipt and locator without altering data. Missing values do not prove
  non-disclosure; absence checks are 'no contradiction', not verified data.
- Fixture verification is distinct from fresh operating server retrieval.
  Missing, mismatched, later-revised and provisional-source checks remain
  open, including all-field completeness and financial institution regulatory
  solvency ratios. No issuer-specific production rules.
