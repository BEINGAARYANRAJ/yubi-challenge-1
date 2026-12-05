# Yubi Engineering Campus Challenge — Problem 1: High-Precision Bond Pricing Engine

A deterministic, high-throughput fixed-income pricing, term-sheet scheduling, risk analytics, and demand-elasticity engine built with pinned Python 3.11 (`libmpdec` 28-digit fixed-precision `Decimal` arithmetic) and zero external runtime dependencies.

## One-Command Execution

Run the full automated invariant test suite, sample portfolio valuation, demand-elasticity clearing models, and 1,000-bond throughput benchmark in one command:

### Option A: Docker (Recommended for Reproducible Container Evaluation)
```bash
docker build -t yubi-bond-pricing:latest . && docker run --rm yubi-bond-pricing:latest
```

### Option B: Local Python 3.11 / Make
```bash
make run
```
Or directly on Windows PowerShell:
```powershell
$env:PYTHONPATH="src"; python -m unittest discover -s tests -v; python -m bond_engine.cli --bench-count 1000 --workers 4
```

### Option C: Custom User Input (Web Workbench, Interactive CLI, or Custom JSON)
1. **Interactive Web UI & REST API (`http://localhost:8000`)**:
   ```bash
   docker run --rm -p 8000:8000 yubi-bond-pricing:latest python -m bond_engine.server
   ```
   Or locally: `PYTHONPATH=src python -m bond_engine.server` (open `http://localhost:8000` in your browser to enter any bond term sheet, curve rates, and demand elasticity, or `POST /api/price`).
2. **Interactive Terminal Prompt**:
   ```bash
   PYTHONPATH=src python -m bond_engine.cli --interactive
   ```
3. **Custom Out-of-Sample JSON Files**:
   ```bash
   PYTHONPATH=src python -m bond_engine.cli --market path/to/market.json --portfolio path/to/bonds.json --elasticity path/to/elasticity.json
   ```

## Architectural Execution Flow

1. **Market Data & Validation (`src/bond_engine/market_data.py`)**:
   - Loads `MarketSnapshot` (benchmark zero curve, sector credit spread curves, holiday calendar, staleness guard).
   - Supports `LOG_LINEAR_DF` (log-linear discount factor interpolation) and `LINEAR_ZERO` interpolation, plus simple forward-rate extraction for FRNs.
2. **Calendars & Day-Count Engine (`src/bond_engine/calendar.py`, `src/bond_engine/daycount.py`)**:
   - Implements `UNADJUSTED`, `FOLLOWING`, `MODIFIED_FOLLOWING`, `PRECEDING`, `MODIFIED_PRECEDING`, and `T+N` settlement shifting.
   - Implements exact `ACT/360`, `ACT/365F`, `ACT/ACT_ISDA`, `ACT/ACT_ICMA` (including multi-period long-stub splitting), `30/360_US`, and `30E/360`.
3. **Term-Sheet Schedule Generator (`src/bond_engine/schedule.py`)**:
   - Generates schedules for Fixed, Zero-Coupon, Floating-Rate (forward projection + cap/floor/fixing), Step-Up/Step-Down, and Amortizing/Sinking-Fund bonds with `SHORT_FRONT`, `LONG_FRONT`, `SHORT_BACK`, `LONG_BACK` stubs and `EOM` leap-year snapping.
4. **Valuation & Risk Solver (`src/bond_engine/pricing.py`)**:
   - Computes exact accrued interest (including ex-dividend negative accrued), curve dirty/clean price, hybrid safeguarded Newton-Raphson + Brent YTM solver, Z-spread solver, Macaulay/Modified Duration, finite-difference DV01, analytical Convexity, and Yield-to-Worst across call schedules.
5. **Price Elasticity & Market Clearing (`src/bond_engine/elasticity.py`)**:
   - Models `ConstantElasticityDemand`, `LogisticDemandCurve`, and `OrderBookDemand` tranches; computes point/arc price elasticity, yield elasticity, market-clearing price/yield, issuance proceeds, and +10% supply-shock price impact.
6. **Deterministic Batch Engine (`src/bond_engine/engine.py`)**:
   - Executes multi-worker batches with canonical index re-assembly so single-worker and multi-worker outputs produce identical SHA-256 digests (`deterministic_parity_verified: true`) while recording `P50`/`P95`/`P99` per-bond latencies.

## Repository Layout
```text
yubi-challenge-1/
├── README.md
├── SUBMISSION.md
├── Dockerfile
├── Makefile
├── pyproject.toml
├── sample_data/
│   ├── market_data.json
│   └── bonds_portfolio.json
├── src/bond_engine/
│   ├── calendar.py
│   ├── daycount.py
│   ├── schedule.py
│   ├── market_data.py
│   ├── pricing.py
│   ├── elasticity.py
│   ├── engine.py
│   ├── benchmark.py
│   └── cli.py
└── tests/
    ├── test_daycount.py
    ├── test_schedule.py
    ├── test_pricing.py
    ├── test_elasticity.py
    └── test_invariants.py
```
