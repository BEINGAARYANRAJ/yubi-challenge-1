"""Deterministic high-throughput batch pricing engine with latency telemetry."""

from __future__ import annotations

import hashlib
import os
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import List, Sequence, Tuple

from bond_engine.market_data import MarketSnapshot
from bond_engine.pricing import price_bond
from bond_engine.types import BondSpec, PricingResult, ZERO


@dataclass(frozen=True, slots=True)
class BatchJob:
    """Single bond valuation request in a batch."""

    bond: BondSpec
    settlement_date: date | None = None
    flat_yield: Decimal | None = None
    market_clean_price: Decimal | None = None
    z_spread: Decimal = ZERO
    include_ytw: bool = True


@dataclass(frozen=True, slots=True)
class BatchMetrics:
    """Throughput, latency percentiles, and deterministic digest over batch results."""

    total_bonds: int
    workers: int
    total_elapsed_ms: float
    throughput_bonds_per_sec: float
    p50_latency_us: float
    p95_latency_us: float
    p99_latency_us: float
    result_digest_sha256: str


@dataclass(frozen=True, slots=True)
class BatchOutput:
    results: Tuple[PricingResult, ...]
    metrics: BatchMetrics


def _percentile(sorted_values: Sequence[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    lo = int(rank)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = rank - lo
    return sorted_values[lo] * (1.0 - frac) + sorted_values[hi] * frac


def _run_chunk(
    args: Tuple[Sequence[Tuple[int, BatchJob]], MarketSnapshot],
) -> List[Tuple[int, PricingResult, float]]:
    indexed_jobs, market = args
    chunk_out: List[Tuple[int, PricingResult, float]] = []
    for idx, job in indexed_jobs:
        t0 = time.perf_counter_ns()
        res = price_bond(
            job.bond,
            market,
            settlement_date=job.settlement_date,
            flat_yield=job.flat_yield,
            market_clean_price=job.market_clean_price,
            z_spread=job.z_spread,
            include_ytw=job.include_ytw,
        )
        elapsed_us = (time.perf_counter_ns() - t0) / 1000.0
        chunk_out.append((idx, res, elapsed_us))
    return chunk_out


def compute_results_digest(results: Sequence[PricingResult]) -> str:
    """Compute canonical SHA-256 over quantized deterministic pricing fields."""
    h = hashlib.sha256()
    for r in results:
        payload = (
            f"{r.bond_id}|{r.valuation_date}|{r.settlement_date}|"
            f"{r.dirty_price}|{r.clean_price}|{r.accrued_interest}|{r.ytm}|"
            f"{r.macaulay_duration}|{r.modified_duration}|{r.dv01}|{r.convexity}|"
            f"{r.z_spread}|{r.yield_to_worst}|{r.worst_workout_date}|{r.cashflow_count}\n"
        )
        h.update(payload.encode("utf-8"))
    return h.hexdigest()


class BatchPricingEngine:
    """Deterministic multi-worker bond pricing engine."""

    def __init__(self, workers: int = 1, execution_mode: str = "process") -> None:
        if workers < 1:
            raise ValueError("workers must be >= 1")
        if execution_mode not in ("process", "thread"):
            raise ValueError("execution_mode must be 'process' or 'thread'")
        self.workers = workers
        self.execution_mode = execution_mode

    def price_batch(
        self,
        jobs: Sequence[BatchJob],
        market: MarketSnapshot,
        *,
        reference_time: datetime | None = None,
    ) -> BatchOutput:
        market.validate_freshness(reference_time)
        n = len(jobs)
        if n == 0:
            return BatchOutput(
                results=(),
                metrics=BatchMetrics(
                    total_bonds=0,
                    workers=self.workers,
                    total_elapsed_ms=0.0,
                    throughput_bonds_per_sec=0.0,
                    p50_latency_us=0.0,
                    p95_latency_us=0.0,
                    p99_latency_us=0.0,
                    result_digest_sha256=compute_results_digest(()),
                ),
            )

        t_start = time.perf_counter_ns()
        indexed = list(enumerate(jobs))

        if self.workers == 1 or n < 32:
            raw = _run_chunk((indexed, market))
        else:
            effective_workers = min(self.workers, n, os.cpu_count() or self.workers)
            chunk_size = (n + effective_workers - 1) // effective_workers
            chunks = [
                (indexed[i : i + chunk_size], market)
                for i in range(0, n, chunk_size)
            ]
            raw = []
            pool_cls = ProcessPoolExecutor if self.execution_mode == "process" else ThreadPoolExecutor
            with pool_cls(max_workers=effective_workers) as pool:
                for chunk_res in pool.map(_run_chunk, chunks):
                    raw.extend(chunk_res)

        # Canonical index sort guarantees order-independent determinism
        raw.sort(key=lambda item: item[0])
        ordered_results = tuple(item[1] for item in raw)
        latencies_us = sorted(item[2] for item in raw)

        total_elapsed_ns = max(1, time.perf_counter_ns() - t_start)
        total_elapsed_ms = total_elapsed_ns / 1_000_000.0
        throughput = n / (total_elapsed_ns / 1_000_000_000.0)

        metrics = BatchMetrics(
            total_bonds=n,
            workers=self.workers,
            total_elapsed_ms=round(total_elapsed_ms, 3),
            throughput_bonds_per_sec=round(throughput, 2),
            p50_latency_us=round(_percentile(latencies_us, 50.0), 2),
            p95_latency_us=round(_percentile(latencies_us, 95.0), 2),
            p99_latency_us=round(_percentile(latencies_us, 99.0), 2),
            result_digest_sha256=compute_results_digest(ordered_results),
        )
        return BatchOutput(results=ordered_results, metrics=metrics)
