# ARGUS debt early warning (phase 1)

## Method and scope
- Issuer-level OFS cash snapshot; consolidated cash is separate and not transferable by assumption.
- 30/90/180/365-day known principal schedules include identified acceleration/default disclosures (latest per instrument, actual unpaid total preferred). No assumption that a publicly reported event remains unpaid today: the figure is the disclosed exposure and subsequent settlement needs verification.
- 0 is a result for the observed schedule only; no inventory plus no event yields unknown. Restricted cash is excluded only if known; otherwise gross cash is an upper bound, and the cash-only shortfall is a lower bound with respect to that cash assumption. It is not total corporate cash need.
- Debt stress uses the same outstanding instrument at most once in each scenario. Conditional scenarios: full put exercise, covenant / EOD clause candidate single-event stress, explicitly identified cross links (threshold and distinction between cross-default/acceleration), uncertain overdue schedule, and generic largest-bond immediate payment sensitivity (no trigger or probability assumed).
- Contract extracts are local excerpts, not legal opinions; ambiguous activation and links are kept unknown. Cross-chain arithmetic requires explicit structured links and does not treat unnamed debt as accelerated. Court orders, cure rights and settlement/amendments need separate verification.
- CFO sensitivity = TTM CFO × horizon / 365, signed, not a confirmed resource. Confirmed credit line shown separately, conditional draw scenario only with available cash and no identified immediate event. Twelve-month total principal, short-term borrowing and current portion of long-term loans displayed separately to avoid double-counting accounting balance and face value.
- Risk screen uses integrated grade (max of independently calculated structural and debt warning categories; actual critical event overrides); underlying financial score remains unmodified. Thresholds in debt_stress.THRESHOLDS.
- Replay filters by public dates, includes quarter-end / pre-event checkpoints. Collection extends periodic history and retains newly collected original inventory versions separately. A quarter-end is not a disclosure date: missing historical information is not filled from later reports.
- Prioritized verification: regression fixtures supplied for the 14th CB (actual amount, date, and correction chronology), restricted/unknown cash, no double counting, threshold/cycle/activation cross-chain test. These are not proof of out-of-sample default prediction.

## Remaining scope
- Full bank-loan contract inventory, general/unnamed cross-default clauses, legal validity of amendments, actual remaining credit-event debt as of today, complete KRX independent collection and full point-in-time backfill are not yet independently verified.
- A broad sample of normal and distressed firms, reliable event labels, calibration / false-positive testing, exact multi-debt covenant computation, independent historical funding validation and legal review are still required before treating the system as a default prediction model.
- No exact probability of future default is produced.
