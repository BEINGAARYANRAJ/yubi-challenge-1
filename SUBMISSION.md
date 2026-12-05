**Submission Header:** Problem 1 – High-Precision Bond Pricing Engine  
**Candidate Name:** Aaryan Raj  
**Institution & Roll Identifier:** Vellore Institute of Technology, Vellore | 23BCE0243  
**GitHub Repository Link:** https://github.com/BEINGAARYANRAJ/yubi-challenge-1  
**Target Commit Hash:** bb8931d258bb09d471ac9b930aec97d70e2dd554

## 1. Problem Definition
Institutional debt platforms require a deterministic, high-throughput bond pricing engine capable of valuing heterogeneous fixed-income term sheets—fixed, zero-coupon, floating-rate, step-up, amortizing, and callable structures—under strict day-count, stub, and business-day conventions. Beyond theoretical discounted cash-flow valuation, primary issuance and secondary execution require quantifying how investor demand responds to price and yield movements via price elasticity of demand ($\varepsilon_d$).

## 2. Solution Approach with Use Case
**User Workflow:**
1. Ingest a validated `MarketSnapshot` (benchmark zero curve, sector spread curves, holiday calendar, staleness guard) and `BondSpec` portfolio JSON.
2. Generate deterministic cash-flow schedules applying `EOM`, stub (`SHORT/LONG_FRONT/BACK`), and business-day adjustments.
3. Price bonds via curve discounting or market clean price, solving `YTM`, `Z-spread`, `YTW`, `Accrued`, `Duration`, `DV01`, and `Convexity`.
4. Run demand-clearing (`solve_market_clearing`) across isoelastic, logistic book-building, or institutional limit-order tranches to determine clearing clean price, yield elasticity, and supply-shock price impact.

**Decision Trade-off:** Chose 28-digit `Decimal` (`libmpdec`, `ROUND_HALF_EVEN`) over IEEE-754 `float64` to guarantee zero binary drift and bit-for-bit cross-worker determinism, trading raw SIMD peak speed for audit-grade financial exactness.

## 3. User Interface Design
Provides three interfaces with zero external dependencies: (1) a single-command batch JSON CLI (`python -m bond_engine.cli`) accepting custom `--market`, `--portfolio`, `--elasticity`, `--stdin-json`, and `--interactive` terminal prompts; (2) a built-in Web Workbench & REST API (`python -m bond_engine.server`, `GET /`, `POST /api/price`) where users enter arbitrary term sheets, curve tenors, and demand elasticity to inspect prices, Greeks, and cash-flow tables live.

## 4. System Architecture & Technical Approach
- **Financial Math & Curves (`market_data.py`, `daycount.py`, `schedule.py`):** Continuous zero curves with binary-search bracketing and `LOG_LINEAR_DF` / `LINEAR_ZERO` interpolation; exact `ACT/360`, `ACT/365F`, `ACT/ACT_ISDA`, `ACT/ACT_ICMA` (multi-period notional splitting for long stubs), `30/360_US`, and `30E/360` fractions.
- **Root-Finding & Greeks (`pricing.py`):** Safeguarded Newton-Raphson with closed-form `dP/dy` and Brent's method bracketed fallback (`tol=1e-12`) for `YTM`, `Z-spread`, and `YTW` across call schedules. Analytical Macaulay/Modified Duration and Convexity use an exact algebraic recurrence (`df_k = df_{k-1}/(1+y/f)`) on regular periods.
- **Elasticity (`elasticity.py`):** Supports isoelastic ($Q_0(P/P_0)^\varepsilon$), logistic book-building ($Q_{\max}/(1+e^{k(P-P_{\text{mid}})})$), and smoothed piecewise-linear order books, deriving yield elasticity $\varepsilon_y = -\varepsilon_d \cdot \text{ModDur} \cdot y$.
- **Concurrency (`engine.py`):** `BatchPricingEngine` partitions jobs across `ProcessPoolExecutor` workers and re-sorts by canonical input index so output digests are order-independent.

## 5. Invariants, Concurrency & Edge Conditions
Guaranteed non-negotiable invariants verified in `tests/test_invariants.py`:
- `dirty_price - clean_price == accrued_interest` (including negative ex-dividend accrued).
- Strict price-yield monotonicity (`P(y_1) > P(y_2)` for `y_1 < y_2`) and positive convexity for option-free bonds.
- Principal conservation (`sum(principal) == face_value`) on amortizing schedules.
- Law of demand ($\varepsilon_d \le 0$) across all demand models.
- Cross-worker & permutation determinism (`SHA-256(workers=1) == SHA-256(workers=4)`).
- Adversarial edge cases tested: `2024-02-29` leap EOM snapping, `-2%` to `+150%` yields, long front/back ICMA stubs, stale market rejection, and invalid term-sheet rejection.

## 6. Empirical Benchmarks & Performance Metrics
**Environment:** Windows 11, Python 3.11.5 (`_decimal` C backend), 1,000 randomized synthetic out-of-sample bonds (fixed, ZCB, FRN, callable across 2–15Y tenors and all 6 day counts):
- **Sequential (1 worker):** `2683.90 ms`, `372.59 bonds/sec`, `P50 = 2148.00 us`, `P95 = 6845.35 us`, `P99 = 8941.74 us`.
- **Parallel (4 workers):** `1303.04 ms`, `767.44 bonds/sec` (`2.06x` speedup), `P50 = 2079.80 us`, `P95 = 7305.44 us`, `P99 = 9983.54 us`.
- **Deterministic Parity:** `SHA-256` matched identically (`2b04bd6ce55e5dfa8f94e33f700e913b090bf3e80c0b19f778adfae0599cb05c`).
- **Test Suite:** 29/29 unit, API, and invariant tests passed in `3.138 s`.

## 7. Trade-Off Analysis & Scalability Limits
- **Trade-off:** Immutable frozen dataclasses + `Decimal` prioritize correctness and runtime flexibility over Cython/Rust memory compactness.
- **10× Scale Bottlenecks:** At `10,000+` bonds per batch, repeated per-cash-flow `Decimal.exp()`/`ln()` curve queries, per-bond `date` arithmetic, and Python `pickle` IPC overhead dominate CPU time.
- **Remediation:** Pre-memoize curve discount factors by `(payment_date, sector)` per market tick, vectorize batch pricing in Rust (`rust_decimal` + `rayon`) or Cython shared-memory buffers, and expose a gRPC/Arrow IPC microservice.

## 8. AI Assistance Audit Log (Mandatory)
- **Tools Used:** Gemini (Google Antigravity coding assistant).
- **Diagnosed Flaws & Fixes:**
  1. *Synthetic Benchmark Date Overflow:* Initial AI-generated portfolio generator sampled day `30` in February (`date(year, 2, 30)`), raising `ValueError` under 1,000-bond testing. Diagnosed and fixed by clamping day with `last_day_of_month(year, month)`.
  2. *Decimal Scientific Notation & Recurrence Optimization:* AI initially serialized zero accrued via `str(Decimal)` producing `"0E-8"` in JSON, and computed `(1+y/f)^(-n)` via transcendental `exp/ln` per coupon; fixed serialization with `format(val, "f")` and replaced regular-step powers with exact algebraic recurrence `df_k = df_{k-1}/(1+y/f)`.
