# Fit times and memory in StataFlow 1.5.0

These measurements compare complete model fits against [1.4.0](https://github.com/ZhenHaoFu810/StataFlow/tree/v1.4.0) on the same Windows host with Python 3.11.7, NumPy 1.26.4, pandas 2.3.3 and SciPy 1.17.1. Both versions used one BLAS thread, identical seeded inputs and the same [benchmark script](../../scripts/benchmark_fits.py). Each timing includes the Python wrapper, sample selection, estimation, inference and result construction. Startup, data generation, display and calls to Stata are excluded.

## Results

Times are pooled medians of 28 timed fits per version, in milliseconds. Speedup divides the 1.4.0 median by the 1.5.0 median before rounding. The range shows ratios of paired run medians, which vary with system load and execution order. Each memory column gives the median peak allocation in MiB from four additional fits measured with `tracemalloc`. These numbers exclude untraced native allocations and do not estimate total process memory.

| Model | Rows | 1.4.0 ms | 1.5.0 ms | Speedup | Range | 1.4.0 MiB | 1.5.0 MiB |
|---|---:|---:|---:|---:|---:|---:|---:|
| Clustered OLS | 50,000 | 574.69 | 12.13 | 47.37x | 34.06–72.77x | 9.04 | 12.46 |
| Panel FE, robust | 4,000 | 470.63 | 4.10 | 114.79x | 81.49–162.10x | 38.93 | 0.72 |
| Two-way FE, clustered | 50,000 | 1250.13 | 20.03 | 62.42x | 57.56–98.60x | 16.16 | 10.38 |
| Absorbed IV with first stage | 1,920 | 156.83 | 6.77 | 23.17x | 22.02–39.64x | 15.56 | 0.60 |
| Event study, clustered | 1,760 | 615.33 | 16.45 | 37.40x | 36.23–39.06x | 1.33 | 2.24 |
| DID imputation, all horizons | 8,000 | 1202.58 | 48.06 | 25.02x | 22.94–28.63x | 136.83 | 4.61 |
| PPML with two fixed effects | 720 | 20.39 | 10.85 | 1.88x | 1.80–1.96x | 2.64 | 0.29 |
| CSDID, regression adjustment | 4,000 | 558.81 | 13.06 | 42.79x | 40.81–46.41x | 4.05 | 1.23 |
| Poisson, clustered | 50,000 | 658.86 | 43.81 | 15.04x | 14.71–16.44x | 9.75 | 9.03 |
| RD, automatic MSE bandwidth | 50,000 | 5638.38 | 80.53 | 70.02x | 49.49–103.13x | 13.59 | 14.46 |

The larger panel gains come from avoiding full dummy matrices and repeated group scans. The clustered OLS, event-study and RD examples use more traced memory in 1.5.0. In the imputation example peak traced allocations fell from about 137 MiB to 5 MiB. The workload uses unit intercepts. Unit-specific slopes require a different design. The timing ratios describe these inputs and this machine. They are sensitive to the number of groups, panel balance, sparsity and numerical convergence.

[Download the timings, peak allocations and model outputs](../../research/results/validation/benchmark-1.5.0.json). All ten comparisons retained the same observation counts and coefficient names. We matched point estimates and standard errors by name across all runs. For the nine non-RD workloads the largest absolute changes were `2.331e-14` for coefficients and `3.308e-15` for standard errors. In the automatic RD example these differences were `3.981e-9` and `3.552e-9`, respectively. These are regression checks on the chosen workloads. Other designs can produce different answers after the [statistical corrections](../../CHANGELOG.md#150---2026-12-28). The [Stata validation report](../../VALIDATION.md) covers accuracy.

## Reproduce

Use two environments with the same Python and library versions. Install each release and `threadpoolctl` in its own environment. Copy this version's benchmark script to an otherwise empty directory. Run it with the indicated interpreter in the order below. The script prints the package version and import path. Check both if you have an editable installation.

```bash
python150 benchmark_fits.py a150.json --repeat 7 --memory
python140 benchmark_fits.py a140.json --repeat 7 --memory
python140 benchmark_fits.py b140.json --repeat 7 --memory
python150 benchmark_fits.py b150.json --repeat 7 --memory
python150 benchmark_fits.py c150.json --repeat 7 --memory --reverse
python140 benchmark_fits.py c140.json --repeat 7 --memory --reverse
python140 benchmark_fits.py d140.json --repeat 7 --memory --reverse
python150 benchmark_fits.py d150.json --repeat 7 --memory --reverse
```

Replace `python140` and `python150` with the paths to your two interpreters. Each process fits each workload once to warm up, then records seven elapsed times with `perf_counter`, with garbage collection before each timer starts. The separate traced fit follows the timings. Reversing the workload order moves the first models to the end of the process. For one case, append `--only reghdfe_cluster_50k`.
