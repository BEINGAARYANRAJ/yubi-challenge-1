"""Zero-dependency HTTP REST API & Interactive Web Workbench for custom bond pricing."""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime
from decimal import Decimal
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
from typing import Any, Dict, Tuple

_SRC_DIR = str(Path(__file__).resolve().parent.parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from bond_engine.calendar import HolidayCalendar
from bond_engine.elasticity import (
    ConstantElasticityDemand,
    LogisticDemandCurve,
    OrderBookDemand,
    OrderTranche,
    solve_market_clearing,
)
from bond_engine.market_data import CurveInterpolation, CurvePoint, MarketSnapshot, SpreadCurve, YieldCurve
from bond_engine.pricing import price_bond
from bond_engine.schedule import generate_cashflow_schedule
from bond_engine.types import (
    AmortizationStep,
    BondSpec,
    BondType,
    BusinessDayConvention,
    CouponStep,
    DayCountConvention,
    OptionScheduleItem,
    OptionType,
    StubConvention,
)

WORKBENCH_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Yubi — High-Precision Bond Pricing &amp; Elasticity Engine</title>
  <style>
    :root {
      --bg: #faf9f6;
      --surface: #ffffff;
      --border: #e5e7eb;
      --ink: #0f172a;
      --muted: #526075;
      --coral: #f26444;
      --coral-hover: #e25333;
      --navy: #111827;
      --peach: #fdebe5;
      --lavender: #dfe3f4;
      --ok: #059669;
    }
    * { box-sizing: border-box; font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }
    body { margin: 0; background: var(--bg); color: var(--ink); }

    /* Top Navbar */
    .nav {
      position: sticky; top: 0; z-index: 20;
      background: rgba(255, 255, 255, 0.94); backdrop-filter: blur(8px);
      border-bottom: 1px solid var(--border);
      padding: 12px 32px; display: flex; align-items: center; justify-content: space-between;
    }
    .brand { display: flex; align-items: center; gap: 10px; font-weight: 700; font-size: 20px; color: var(--navy); letter-spacing: -0.02em; }
    .nav-links { display: flex; gap: 24px; font-size: 14px; color: var(--muted); font-weight: 500; }
    .nav-links a { color: inherit; text-decoration: none; }
    .nav-links a:hover { color: var(--navy); }
    .nav-actions { display: flex; gap: 10px; align-items: center; }
    .btn-outline {
      padding: 8px 16px; border-radius: 8px; border: 1px solid var(--border);
      background: var(--surface); color: var(--navy); font-size: 13px; font-weight: 600; cursor: pointer;
    }
    .btn-outline:hover { border-color: #cbd5e1; background: #f8fafc; }
    .btn-dark {
      padding: 9px 18px; border-radius: 8px; border: 0;
      background: var(--navy); color: #fff; font-size: 13px; font-weight: 600; cursor: pointer;
    }
    .btn-dark:hover { background: #1e293b; }

    /* Hero Banner */
    .hero {
      position: relative; overflow: hidden;
      padding: 44px 32px 48px; text-align: center;
      background:
        radial-gradient(circle at 22% 88%, rgba(242, 100, 68, 0.22) 0, rgba(242, 100, 68, 0.22) 110px, transparent 111px),
        linear-gradient(122deg, #fdeee9 0%, #f9e6df 46%, #dde1f3 78%, #faf8f2 100%);
      border-bottom: 1px solid var(--border);
    }
    .hero h1 {
      margin: 0 auto; max-width: 780px; font-size: clamp(28px, 4vw, 44px);
      line-height: 1.12; letter-spacing: -0.03em; font-weight: 800; color: var(--navy);
    }
    .hero h1 .accent {
      background: linear-gradient(90deg, #e05a3a 0%, #a56478 55%, #6a6d8e 100%);
      -webkit-background-clip: text; -webkit-text-fill-color: transparent;
    }
    .hero p {
      margin: 12px auto 22px; max-width: 640px; font-size: 15px; line-height: 1.55; color: var(--muted);
    }
    .hero-cta { display: flex; justify-content: center; gap: 10px; flex-wrap: wrap; }
    .btn-coral {
      padding: 11px 22px; border-radius: 8px; border: 0;
      background: var(--coral); color: #fff; font-size: 14px; font-weight: 600; cursor: pointer;
      box-shadow: 0 4px 14px rgba(242, 100, 68, 0.28);
    }
    .btn-coral:hover { background: var(--coral-hover); }
    .preset-pill {
      padding: 8px 14px; border-radius: 999px; border: 1px solid rgba(15, 23, 42, 0.12);
      background: rgba(255, 255, 255, 0.85); color: var(--navy); font-size: 12px; font-weight: 600; cursor: pointer;
    }
    .preset-pill:hover { background: #fff; border-color: var(--coral); color: var(--coral); }

    /* Main Container */
    .container { max-width: 1240px; margin: 28px auto 48px; padding: 0 24px; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap: 20px; }
    .card {
      background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 20px 22px;
      box-shadow: 0 2px 10px rgba(15, 23, 42, 0.03);
    }
    .card-header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; }
    .card h2 { margin: 0; font-size: 16px; font-weight: 700; color: var(--navy); }
    .badge { font-size: 11px; font-weight: 600; padding: 3px 9px; border-radius: 999px; background: var(--peach); color: #c2410c; }
    label { display: block; font-size: 12px; font-weight: 600; color: var(--muted); margin-top: 10px; }
    input, select, textarea {
      width: 100%; margin-top: 5px; padding: 9px 11px; border-radius: 8px;
      border: 1px solid #d5dbe5; background: #fcfcfd; color: var(--ink); font-size: 13px;
      transition: border-color 0.15s ease, box-shadow 0.15s ease;
    }
    input:focus, select:focus, textarea:focus {
      outline: none; border-color: var(--coral); box-shadow: 0 0 0 3px rgba(242, 100, 68, 0.14); background: #fff;
    }
    .row { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
    .submit-btn {
      margin-top: 16px; width: 100%; padding: 11px 18px; border: 0; border-radius: 8px;
      background: var(--coral); color: #fff; font-size: 14px; font-weight: 600; cursor: pointer;
      box-shadow: 0 4px 12px rgba(242, 100, 68, 0.24);
    }
    .submit-btn:hover { background: var(--coral-hover); }
    .err { color: #dc2626; font-size: 13px; font-weight: 500; margin-top: 10px; }

    /* Results & Metrics */
    .results-card { margin-top: 22px; }
    .metrics { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin-top: 14px; }
    .metric {
      background: #f8fafc; border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px;
    }
    .metric .k { font-size: 11px; font-weight: 600; color: var(--muted); text-transform: uppercase; letter-spacing: 0.03em; }
    .metric .v { font-size: 17px; font-weight: 700; margin-top: 5px; color: var(--navy); font-variant-numeric: tabular-nums; }
    .metric.highlight { background: #fff7f5; border-color: #fed7cc; }
    .metric.highlight .v { color: #d94826; }

    .table-wrap { overflow-x: auto; margin-top: 18px; border: 1px solid var(--border); border-radius: 10px; }
    table { width: 100%; border-collapse: collapse; font-size: 13px; font-variant-numeric: tabular-nums; }
    thead th {
      background: #f8fafc; color: var(--muted); font-size: 11px; font-weight: 700;
      text-transform: uppercase; letter-spacing: 0.04em; padding: 10px 12px; border-bottom: 1px solid var(--border); text-align: right;
    }
    tbody td { border-bottom: 1px solid #f1f5f9; padding: 9px 12px; text-align: right; color: var(--ink); }
    tbody tr:hover { background: #fff9f7; }
    th:first-child, td:first-child { text-align: left; font-weight: 600; }
  </style>
</head>
<body>
  <header class="nav">
    <div class="brand">
      <svg width="26" height="26" viewBox="0 0 32 32" fill="none" aria-hidden="true">
        <path d="M9 7L16 15.5L23 7" stroke="#111827" stroke-width="4.2" stroke-linecap="round" stroke-linejoin="round"/>
        <path d="M16 15.5V25" stroke="#111827" stroke-width="4.2" stroke-linecap="round"/>
        <circle cx="9" cy="7" r="3.2" fill="#5BB9A4"/>
        <circle cx="23" cy="7" r="3.2" fill="#F6C344"/>
        <circle cx="16" cy="25" r="3.2" fill="#F26444"/>
      </svg>
      <span>Yubi <span style="font-weight:500;color:#64748b;font-size:14px;">Bond Engine</span></span>
    </div>
    <nav class="nav-links">
      <a href="#term-sheet">Term Sheet</a>
      <a href="#market-curve">Curve &amp; Elasticity</a>
      <a href="#results">Valuation &amp; Schedule</a>
    </nav>
    <div class="nav-actions">
      <button class="btn-outline" type="button" onclick="loadPreset('FIXED_GSEC')">Reset Sample</button>
      <button class="btn-dark" type="button" onclick="runValuation()">Price &amp; Solve &rsaquo;</button>
    </div>
  </header>

  <section class="hero">
    <h1>Built for Precision<br/>Engineered for <span class="accent">Trust</span></h1>
    <p>Deterministic 28-digit fixed-income pricing across complex term-sheet conventions, day-count fractions, cash-flow schedules, and market-clearing price elasticity of demand.</p>
    <div class="hero-cta">
      <button class="btn-coral" type="button" onclick="runValuation()">Price Bond &amp; Solve Clearing &rsaquo;</button>
      <button class="preset-pill" type="button" onclick="loadPreset('FIXED_GSEC')">10Y Fixed G-Sec</button>
      <button class="preset-pill" type="button" onclick="loadPreset('FRN_ACT360')">Floating Rate (ACT/360)</button>
      <button class="preset-pill" type="button" onclick="loadPreset('ZCB_DISCOUNT')">Zero-Coupon Bond</button>
    </div>
  </section>

  <main class="container">
    <div class="grid">
      <section class="card" id="term-sheet">
        <div class="card-header">
          <h2>1. Custom Bond Term Sheet</h2>
          <span class="badge">28-Digit Decimal</span>
        </div>
        <div class="row">
          <div><label>Bond ID</label><input id="bond_id" value="CUSTOM_CORP_2031" /></div>
          <div><label>Bond Type</label>
            <select id="bond_type">
              <option value="FIXED">FIXED</option>
              <option value="ZERO_COUPON">ZERO_COUPON</option>
              <option value="FLOATING">FLOATING</option>
              <option value="STEP_UP">STEP_UP</option>
              <option value="AMORTIZING">AMORTIZING</option>
            </select>
          </div>
        </div>
        <div class="row">
          <div><label>Issue Date</label><input id="issue_date" type="date" value="2026-01-15" /></div>
          <div><label>Maturity Date</label><input id="maturity_date" type="date" value="2031-01-15" /></div>
        </div>
        <div class="row">
          <div><label>Face Value</label><input id="face_value" value="100" /></div>
          <div><label>Coupon Rate (decimal, e.g. 0.085)</label><input id="coupon_rate" value="0.085" /></div>
        </div>
        <div class="row">
          <div><label>Frequency (0,1,2,4,12)</label><input id="frequency" value="2" /></div>
          <div><label>Day Count</label>
            <select id="day_count">
              <option value="ACT/ACT_ICMA">ACT/ACT_ICMA</option>
              <option value="ACT/ACT_ISDA">ACT/ACT_ISDA</option>
              <option value="30/360_US">30/360_US</option>
              <option value="30E/360">30E/360</option>
              <option value="ACT/365F">ACT/365F</option>
              <option value="ACT/360">ACT/360</option>
            </select>
          </div>
        </div>
        <div class="row">
          <div><label>Stub Convention</label>
            <select id="stub_convention">
              <option value="SHORT_FRONT">SHORT_FRONT</option>
              <option value="LONG_FRONT">LONG_FRONT</option>
              <option value="SHORT_BACK">SHORT_BACK</option>
              <option value="LONG_BACK">LONG_BACK</option>
            </select>
          </div>
          <div><label>Business Day Convention</label>
            <select id="bdc">
              <option value="MODIFIED_FOLLOWING">MODIFIED_FOLLOWING</option>
              <option value="FOLLOWING">FOLLOWING</option>
              <option value="PRECEDING">PRECEDING</option>
              <option value="UNADJUSTED">UNADJUSTED</option>
            </select>
          </div>
        </div>
        <div class="row">
          <div><label>Valuation Date</label><input id="valuation_date" type="date" value="2026-12-04" /></div>
          <div><label>Flat Yield override (optional)</label><input id="flat_yield" placeholder="Leave blank to use curve" /></div>
        </div>
        <div class="row">
          <div><label>Market Clean Price override (optional)</label><input id="market_clean_price" placeholder="Leave blank to use curve" /></div>
          <div><label>Z-Spread (decimal, e.g. 0.005)</label><input id="z_spread" value="0" /></div>
        </div>
      </section>

      <section class="card" id="market-curve">
        <div class="card-header">
          <h2>2. Market Curve &amp; Price Elasticity</h2>
          <span class="badge">Brent + Newton-Raphson</span>
        </div>
        <label>Zero Curve Tenors &amp; Rates (JSON array)</label>
        <textarea id="curve_points" rows="4">[{"tenor_years":"1.0","zero_rate":"0.066"},{"tenor_years":"5.0","zero_rate":"0.070"},{"tenor_years":"10.0","zero_rate":"0.073"}]</textarea>
        <div class="row">
          <div><label>Credit Spread (decimal)</label><input id="credit_spread" value="0.012" /></div>
          <div><label>Target Issuance Supply</label><input id="target_supply" value="525" /></div>
        </div>
        <div class="row">
          <div><label>Demand Reference Price P0</label><input id="ref_price" value="100" /></div>
          <div><label>Demand Reference Qty Q0</label><input id="ref_qty" value="500" /></div>
        </div>
        <div class="row">
          <div><label>Price Elasticity (negative, e.g. -2.5)</label><input id="elasticity" value="-2.5" /></div>
          <div><label>Settlement Days (T+N)</label><input id="settlement_days" value="2" /></div>
        </div>
        <button class="submit-btn" type="button" onclick="runValuation()">Price Bond &amp; Solve Clearing</button>
        <div id="err" class="err"></div>
      </section>
    </div>

    <section class="card results-card" id="results">
      <div class="card-header">
        <h2>3. Valuation, Risk &amp; Elasticity Results</h2>
        <span class="badge" id="status_badge">Ready</span>
      </div>
      <div id="metrics" class="metrics"></div>
      <div class="table-wrap">
        <table id="cf_table"></table>
      </div>
    </section>
  </main>

  <script>
    function loadPreset(name) {
      if (name === 'FIXED_GSEC') {
        document.getElementById('bond_id').value = 'IN002026_GSEC_10Y';
        document.getElementById('bond_type').value = 'FIXED';
        document.getElementById('issue_date').value = '2026-01-15';
        document.getElementById('maturity_date').value = '2031-01-15';
        document.getElementById('coupon_rate').value = '0.085';
        document.getElementById('frequency').value = '2';
        document.getElementById('day_count').value = 'ACT/ACT_ICMA';
        document.getElementById('credit_spread').value = '0.012';
      } else if (name === 'FRN_ACT360') {
        document.getElementById('bond_id').value = 'PSU_FRN_2031';
        document.getElementById('bond_type').value = 'FLOATING';
        document.getElementById('issue_date').value = '2026-01-15';
        document.getElementById('maturity_date').value = '2031-01-15';
        document.getElementById('coupon_rate').value = '0.066';
        document.getElementById('frequency').value = '4';
        document.getElementById('day_count').value = 'ACT/360';
        document.getElementById('credit_spread').value = '0.008';
      } else if (name === 'ZCB_DISCOUNT') {
        document.getElementById('bond_id').value = 'ZCB_2032';
        document.getElementById('bond_type').value = 'ZERO_COUPON';
        document.getElementById('issue_date').value = '2026-04-01';
        document.getElementById('maturity_date').value = '2032-04-01';
        document.getElementById('coupon_rate').value = '0';
        document.getElementById('frequency').value = '0';
        document.getElementById('day_count').value = 'ACT/ACT_ISDA';
        document.getElementById('credit_spread').value = '0.015';
      }
      runValuation();
    }

    async function runValuation() {
      document.getElementById('err').textContent = '';
      document.getElementById('status_badge').textContent = 'Computing...';
      try {
        const payload = {
          valuation_date: document.getElementById('valuation_date').value,
          curve_points: JSON.parse(document.getElementById('curve_points').value),
          credit_spread: document.getElementById('credit_spread').value,
          bond: {
            bond_id: document.getElementById('bond_id').value,
            bond_type: document.getElementById('bond_type').value,
            issue_date: document.getElementById('issue_date').value,
            maturity_date: document.getElementById('maturity_date').value,
            face_value: document.getElementById('face_value').value,
            coupon_rate: document.getElementById('coupon_rate').value,
            frequency: Number(document.getElementById('frequency').value),
            day_count: document.getElementById('day_count').value,
            stub_convention: document.getElementById('stub_convention').value,
            business_day_convention: document.getElementById('bdc').value,
            settlement_days: Number(document.getElementById('settlement_days').value)
          },
          flat_yield: document.getElementById('flat_yield').value || null,
          market_clean_price: document.getElementById('market_clean_price').value || null,
          z_spread: document.getElementById('z_spread').value || "0",
          demand: {
            model_type: "ISOELASTIC",
            target_supply: document.getElementById('target_supply').value,
            reference_price: document.getElementById('ref_price').value,
            reference_quantity: document.getElementById('ref_qty').value,
            elasticity: document.getElementById('elasticity').value
          }
        };
        const resp = await fetch('/api/price', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(payload) });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || 'Request failed');
        const p = data.pricing;
        const c = data.clearing;
        const items = [
          ['Clean Price', p.clean_price, true], ['Dirty Price', p.dirty_price, false],
          ['Accrued Interest', p.accrued_interest, false], ['YTM (%)', p.ytm_pct, true],
          ['Mod Duration', p.mod_duration, false], ['DV01', p.dv01, false],
          ['Convexity', p.convexity, false], ['Clearing Clean Price', c ? c.clearing_clean_price : '-', true],
          ['Clearing YTM (%)', c ? c.clearing_ytm_pct : '-', false], ['Yield Elasticity', c ? c.yield_elasticity : '-', false]
        ];
        document.getElementById('metrics').innerHTML = items.map(([k,v,hi]) =>
          `<div class="metric ${hi ? 'highlight' : ''}"><div class="k">${k}</div><div class="v">${v}</div></div>`
        ).join('');
        document.getElementById('cf_table').innerHTML =
          '<thead><tr><th>#</th><th>Start</th><th>End</th><th>Pay Date</th><th>Rate</th><th>Coupon</th><th>Principal</th><th>Total</th></tr></thead>' +
          '<tbody>' + data.cashflows.map(cf =>
            `<tr><td>${cf.period_index}</td><td>${cf.accrual_start}</td><td>${cf.accrual_end}</td><td>${cf.payment_date}</td><td>${cf.coupon_rate}</td><td>${cf.coupon_amount}</td><td>${cf.principal_amount}</td><td>${cf.total_amount}</td></tr>`
          ).join('') + '</tbody>';
        document.getElementById('status_badge').textContent = `Verified • ${p.bond_id} (${data.cashflows.length} periods)`;
      } catch (e) {
        document.getElementById('err').textContent = e.message;
        document.getElementById('status_badge').textContent = 'Validation Error';
      }
    }
    document.querySelectorAll('select').forEach(el => el.addEventListener('change', runValuation));
    runValuation();
  </script>
</body>
</html>
"""


def parse_bond_spec(raw: Dict[str, Any]) -> BondSpec:
    steps = tuple(
        CouponStep(date.fromisoformat(s["effective_date"]), Decimal(str(s["annual_rate"])))
        for s in raw.get("coupon_steps", [])
    )
    amorts = tuple(
        AmortizationStep(date.fromisoformat(a["payment_date"]), Decimal(str(a["principal_amount"])))
        for a in raw.get("amortization_schedule", [])
    )
    opts = tuple(
        OptionScheduleItem(
            date.fromisoformat(o["exercise_date"]),
            Decimal(str(o["strike_price"])),
            OptionType(o.get("option_type", "CALL")),
        )
        for o in raw.get("option_schedule", [])
    )
    return BondSpec(
        bond_id=raw.get("bond_id", "CUSTOM_BOND"),
        issue_date=date.fromisoformat(raw["issue_date"]),
        maturity_date=date.fromisoformat(raw["maturity_date"]),
        face_value=Decimal(str(raw.get("face_value", "100"))),
        coupon_rate=Decimal(str(raw.get("coupon_rate", "0"))),
        frequency=int(raw.get("frequency", 2)),
        bond_type=BondType(raw.get("bond_type", "FIXED")),
        day_count=DayCountConvention(raw.get("day_count", "ACT/ACT_ICMA")),
        business_day_convention=BusinessDayConvention(
            raw.get("business_day_convention", "MODIFIED_FOLLOWING")
        ),
        stub_convention=StubConvention(raw.get("stub_convention", "SHORT_FRONT")),
        eom_rule=bool(raw.get("eom_rule", True)),
        accrual_adjusted=bool(raw.get("accrual_adjusted", False)),
        settlement_days=int(raw.get("settlement_days", 2)),
        ex_dividend_days=int(raw.get("ex_dividend_days", 0)),
        spread=Decimal(str(raw.get("spread", "0"))),
        floor_rate=Decimal(str(raw["floor_rate"])) if raw.get("floor_rate") is not None else None,
        cap_rate=Decimal(str(raw["cap_rate"])) if raw.get("cap_rate") is not None else None,
        fixing_rate=Decimal(str(raw["fixing_rate"])) if raw.get("fixing_rate") is not None else None,
        coupon_steps=steps,
        amortization_schedule=amorts,
        option_schedule=opts,
        credit_sector=raw.get("credit_sector", "CUSTOM"),
    )


def evaluate_api_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Evaluate a custom JSON pricing + optional demand clearing payload deterministically."""
    val_date = date.fromisoformat(payload.get("valuation_date", date.today().isoformat()))
    pts = tuple(
        CurvePoint(p["tenor_years"], p["zero_rate"])
        for p in payload.get(
            "curve_points",
            [{"tenor_years": "1.0", "zero_rate": "0.065"}, {"tenor_years": "10.0", "zero_rate": "0.072"}],
        )
    )
    bench = YieldCurve(
        curve_id="CUSTOM_CURVE",
        points=pts,
        interpolation=CurveInterpolation(payload.get("interpolation", "LOG_LINEAR_DF")),
    )
    spread_val = Decimal(str(payload.get("credit_spread", "0")))
    bond = parse_bond_spec(payload["bond"])
    market = MarketSnapshot(
        valuation_date=val_date,
        as_of_timestamp=datetime.combine(val_date, datetime.min.time()),
        benchmark_curve=bench,
        spread_curves={
            bond.credit_sector: SpreadCurve(
                bond.credit_sector,
                (CurvePoint("1.0", spread_val), CurvePoint("10.0", spread_val)),
            )
        },
        calendar=HolidayCalendar(),
    )
    flat_y = Decimal(str(payload["flat_yield"])) if payload.get("flat_yield") is not None else None
    mkt_px = (
        Decimal(str(payload["market_clean_price"]))
        if payload.get("market_clean_price") is not None
        else None
    )
    z_sp = Decimal(str(payload.get("z_spread", "0")))

    res = price_bond(
        bond,
        market,
        flat_yield=flat_y,
        market_clean_price=mkt_px,
        z_spread=z_sp,
    )
    schedule = generate_cashflow_schedule(
        bond,
        calendar=market.calendar,
        forward_rate_fn=market.build_forward_rate_fn(bond.day_count) if bond.bond_type == BondType.FLOATING else None,
        valuation_date=val_date,
    )

    clearing_dict = None
    demand_raw = payload.get("demand")
    if demand_raw:
        mtype = demand_raw.get("model_type", "ISOELASTIC")
        if mtype == "ISOELASTIC":
            demand = ConstantElasticityDemand(
                demand_raw["reference_price"],
                demand_raw["reference_quantity"],
                demand_raw["elasticity"],
            )
        elif mtype == "LOGISTIC":
            demand = LogisticDemandCurve(
                demand_raw["max_quantity"],
                demand_raw["midpoint_price"],
                demand_raw["steepness"],
            )
        elif mtype == "ORDER_BOOK":
            demand = OrderBookDemand(
                tuple(
                    OrderTranche(t["bidder_id"], t["limit_price"], t["quantity"])
                    for t in demand_raw["tranches"]
                ),
                price_band=Decimal(str(demand_raw.get("price_band", "0.25"))),
            )
        else:
            raise ValueError(f"Unsupported demand model_type: {mtype}")

        clr = solve_market_clearing(demand, Decimal(str(demand_raw["target_supply"])), bond, market)
        clearing_dict = {
            "clearing_clean_price": format(clr.clearing_clean_price, "f"),
            "clearing_dirty_price": format(clr.clearing_dirty_price, "f"),
            "clearing_ytm_pct": format((clr.clearing_ytm * Decimal("100")).quantize(Decimal("0.0001")), "f"),
            "point_price_elasticity": format(clr.point_price_elasticity.quantize(Decimal("0.0001")), "f"),
            "yield_elasticity": format(clr.yield_elasticity.quantize(Decimal("0.0001")), "f"),
            "issuance_proceeds": format(clr.issuance_proceeds, "f"),
            "supply_shock_10pct_price_impact": format(clr.supply_shock_10pct_price_impact, "f"),
        }

    return {
        "pricing": {
            "bond_id": res.bond_id,
            "settlement_date": res.settlement_date.isoformat(),
            "clean_price": format(res.clean_price, "f"),
            "dirty_price": format(res.dirty_price, "f"),
            "accrued_interest": format(res.accrued_interest, "f"),
            "ytm_pct": format((res.ytm * Decimal("100")).quantize(Decimal("0.0001")), "f"),
            "mod_duration": format(res.modified_duration.quantize(Decimal("0.0001")), "f"),
            "dv01": format(res.dv01.quantize(Decimal("0.0001")), "f"),
            "convexity": format(res.convexity.quantize(Decimal("0.0001")), "f"),
            "z_spread_bps": (
                format((res.z_spread * Decimal("10000")).quantize(Decimal("0.01")), "f")
                if res.z_spread is not None
                else None
            ),
            "ytw_pct": (
                format((res.yield_to_worst * Decimal("100")).quantize(Decimal("0.0001")), "f")
                if res.yield_to_worst is not None
                else None
            ),
        },
        "clearing": clearing_dict,
        "cashflows": [
            {
                "period_index": cf.period_index,
                "accrual_start": cf.accrual_start.isoformat(),
                "accrual_end": cf.accrual_end.isoformat(),
                "payment_date": cf.payment_date.isoformat(),
                "coupon_rate": format(cf.coupon_rate.quantize(Decimal("0.000001")), "f"),
                "coupon_amount": format(cf.coupon_amount, "f"),
                "principal_amount": format(cf.principal_amount, "f"),
                "total_amount": format(cf.total_amount, "f"),
            }
            for cf in schedule
        ],
    }


class BondEngineHandler(BaseHTTPRequestHandler):
    def _send_json(self, status: int, body: Dict[str, Any]) -> None:
        raw = json.dumps(body, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/" or self.path == "/index.html":
            raw = WORKBENCH_HTML.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if self.path == "/health":
            self._send_json(HTTPStatus.OK, {"status": "ok"})
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self) -> None:
        if self.path not in ("/api/price", "/api/clearing"):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length).decode("utf-8")
            payload = json.loads(raw_body)
            result = evaluate_api_payload(payload)
            self._send_json(HTTPStatus.OK, result)
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    def log_message(self, format: str, *args: object) -> None:
        return


def create_server(host: str = "0.0.0.0", port: int = 8000) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), BondEngineHandler)


def app(environ: Dict[str, Any], start_response: Any) -> list[bytes]:
    """PEP-3333 WSGI entrypoint for Vercel / production WSGI servers."""
    method = environ.get("REQUEST_METHOD", "GET").upper()
    path = environ.get("PATH_INFO", "/")

    if method == "GET" and path in ("/", "/index.html"):
        raw = WORKBENCH_HTML.encode("utf-8")
        start_response(
            "200 OK",
            [("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(raw)))],
        )
        return [raw]

    if method == "GET" and path == "/health":
        raw = json.dumps({"status": "ok"}).encode("utf-8")
        start_response(
            "200 OK",
            [("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(raw)))],
        )
        return [raw]

    if method == "POST" and path in ("/api/price", "/api/clearing"):
        try:
            length = int(environ.get("CONTENT_LENGTH") or "0")
            body_bytes = environ["wsgi.input"].read(length) if length > 0 else b"{}"
            payload = json.loads(body_bytes.decode("utf-8"))
            result = evaluate_api_payload(payload)
            raw = json.dumps(result, indent=2).encode("utf-8")
            start_response(
                "200 OK",
                [("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(raw)))],
            )
            return [raw]
        except Exception as exc:
            raw = json.dumps({"error": str(exc)}).encode("utf-8")
            start_response(
                "400 Bad Request",
                [("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(raw)))],
            )
            return [raw]

    raw = json.dumps({"error": "Not found"}).encode("utf-8")
    start_response(
        "404 Not Found",
        [("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(raw)))],
    )
    return [raw]


def main() -> int:
    parser = argparse.ArgumentParser(description="Yubi Bond Pricing Web Workbench & REST API")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    srv = create_server(args.host, args.port)
    print(f"Bond Pricing Workbench listening on http://{args.host}:{args.port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
