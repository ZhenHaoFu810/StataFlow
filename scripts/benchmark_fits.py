"""Benchmark complete fits with deterministic inputs and a single BLAS thread.

Install the desired package and threadpoolctl in an isolated environment.
Run the same copy of this script in both environments. Each JSON output
records all timings and enough model output to check the comparison.
"""

from __future__ import annotations

import argparse
import gc
import json
import platform
import tracemalloc
from collections.abc import Callable
from pathlib import Path
from statistics import median
from time import perf_counter

import numpy as np
import pandas as pd
import scipy
from threadpoolctl import threadpool_limits

import stataflow as sf
from stataflow.results.result import ResultSchema


def _panel(groups: int, periods: int, seed: int = 150) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    uid = np.repeat(np.arange(groups), periods)
    year = np.tile(np.arange(periods), groups)
    x = rng.normal(size=uid.size)
    x2 = rng.normal(size=uid.size)
    cohort = np.where(uid % 3 == 0, 0, np.where(uid % 3 == 1, periods // 2, periods // 2 + 1))
    treat = (cohort > 0) & (year >= cohort)
    y = 1.2 * x + 0.35 * x2 + rng.normal(size=groups)[uid] + rng.normal(size=uid.size) + 1.7 * treat
    return pd.DataFrame(
        dict(
            y=y,
            x=x,
            x2=x2,
            id=uid,
            year=year,
            group=cohort,
            never=(cohort == 0).astype(int),
            cnt=rng.poisson(np.exp(0.5 + 0.12 * x)),
        )
    )


def cases() -> dict[str, Callable[[], ResultSchema]]:
    """Return self-contained workloads, excluding input generation from timing."""
    medium = _panel(500, 8)
    wide = _panel(5000, 10)
    event = _panel(220, 8)
    count = _panel(60, 12)
    iv = _panel(160, 12)
    rng = np.random.default_rng(889)
    iv["z"] = iv.x + rng.normal(size=len(iv))
    did = _panel(800, 10)
    did["first"] = did.group.replace(0, np.nan)
    return {
        "regress_cluster_50k": lambda: sf.regress(wide, "y", ["x", "x2"], vce="cluster", cluster="id"),
        "xtreg_robust_4k": lambda: sf.xtreg_fe(medium, "y", ["x", "x2"], fe="id", vce="robust"),
        "reghdfe_cluster_50k": lambda: sf.reghdfe(
            wide, "y", ["x", "x2"], absorb=["id", "year"], vce="cluster", cluster="id"
        ),
        "ivreghdfe_1920": lambda: sf.ivreghdfe(
            iv,
            "y",
            ["x2"],
            ["x"],
            ["z"],
            absorb="id year",
            vce="cluster",
            cluster="id",
            first=True,
        ),
        "event_cluster_1760": lambda: sf.eventstudyinteract(
            event,
            "y",
            time="year",
            first_treat="group",
            cohort="group",
            control_cohort="never",
            absorb=["id", "year"],
            horizons=[-2, -1, 0, 1, 2],
            omit=-1,
            vce="cluster",
            cluster="id",
        ),
        "did_imputation_8k": lambda: sf.did_imputation(
            did,
            "y",
            "id",
            "year",
            "first",
            allhorizons=True,
            minn=0,
        ),
        "ppml_720": lambda: sf.ppmlhdfe(
            count,
            "cnt",
            ["x", "x2"],
            absorb=["id", "year"],
            vce="cluster",
            cluster="id",
        ),
        "csdid_reg_4k": lambda: sf.csdid(medium, "y", "id", "year", "group", method="reg").estat("simple"),
        "poisson_cluster_50k": lambda: sf.poisson(wide, "cnt", ["x", "x2"], vce="cluster", cluster="id"),
        "rd_mserd_50k": lambda: sf.rdrobust(wide, "y", "x", bwselect="mserd"),
    }


def measure(fit: Callable[[], ResultSchema], repeats: int, memory: bool) -> dict:
    """Warm up once, time full fits, then optionally trace one separate fit."""
    times = []
    result = fit()
    for _ in range(repeats):
        del result
        gc.collect()
        start = perf_counter()
        result = fit()
        times.append(perf_counter() - start)
    record = {
        "seconds": times,
        "median": median(times),
        "n": int(result.sample.nobs),
        "beta": {c.name: float(c.beta) for c in result.coefficients},
        "se": {c.name: float(c.std_err) for c in result.coefficients},
    }
    if memory:
        del result
        gc.collect()
        tracemalloc.start()
        try:
            result = fit()
            record["traced_peak_bytes"] = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    return record


def main() -> None:
    """Record package identity, library versions, per-fit outputs and timings."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--repeat", type=int, default=7)
    parser.add_argument("--memory", action="store_true", help="Measure a separate fit with tracemalloc")
    parser.add_argument("--reverse", action="store_true", help="Run the workloads in reverse order")
    parser.add_argument("--only", nargs="+", help="Run a subset of the named cases")
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    workloads = cases()
    if args.reverse:
        workloads = dict(reversed(workloads.items()))
    if args.only and set(args.only) - workloads.keys():
        parser.error(f"Select case names from {', '.join(workloads)}")
    results = {}
    summary = {
        "python": platform.python_version(),
        "system": platform.system(),
        "numpy": np.__version__,
        "pandas": pd.__version__,
        "scipy": scipy.__version__,
        "version": sf.__version__,
        "blas_threads": 1,
        "fits": results,
    }
    print(f"Benchmarking {sf.__version__} from {sf.__file__}", flush=True)
    with threadpool_limits(limits=1):
        for name, fit in workloads.items():
            if args.only and name not in args.only:
                continue
            results[name] = measure(fit, args.repeat, args.memory)
            args.destination.write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
            print(f"{name}: {results[name]['median'] * 1000:.2f} ms", flush=True)


if __name__ == "__main__":
    main()
