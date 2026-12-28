"""Live Stata 17 model tests and factor-aware marginal effects."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow import Logit, Poisson, Probit, logit, poisson, probit
from stataflow.compat.stata.factor_variables import expand_factor_terms
from tests.stata_validation.test_utils import PROJECT_ROOT, assert_stata_close, run_stata_case, write_case_data
from tests.test_glm_inference import _sample

pytestmark = pytest.mark.stata

# Small errors in z get amplified in relative errors for extreme normal tails.
# The default Mroz probit stopping point moves the AME p-value (~6e-30) by
# ~8e-6 relative to its converged value. Use one precise reference for margins.
_PRECISE = "tolerance(1e-12) ltolerance(1e-13) nrtolerance(1e-13)"


def _samples():
    """Use the same covariate names in synthetic, Mroz and ships comparisons."""
    root = PROJECT_ROOT / "research" / "data" / "public"
    synthetic = _sample()
    synthetic["g"] = np.arange(len(synthetic)) % 3
    synthetic["h"] = (np.arange(len(synthetic)) // 3) % 2
    binary = pd.read_csv(root / "binary" / "mroz.csv")
    ships = pd.read_csv(root / "ppmlhdfe" / "ships.csv")
    yield "synthetic", synthetic, [(logit, Logit, "y"), (probit, Probit, "y"), (poisson, Poisson, "cnt")]
    yield (
        "mroz",
        pd.DataFrame(
            {
                "y": binary.inlf,
                "x": binary.exper / 10,
                "g": binary.kidsge6.clip(upper=2),
            }
        ),
        [(logit, Logit, "y"), (probit, Probit, "y")],
    )
    yield (
        "ships",
        pd.DataFrame(
            {
                "cnt": ships.accident,
                "x": ships.yr_con,
                "g": ships.ship.clip(upper=3) - 1,
            }
        ),
        [(poisson, Poisson, "cnt")],
    )


def _dump(prefix, fields):
    return [f'di as txt "E_{prefix}_{key}=" %24.16e {expr}' for key, expr in fields.items()]


def _reference(lines, marker):
    """Batch related fits into one Stata process, retaining unique field names."""
    do = "\n".join(["version 17", "clear all", "set more off", *lines, f'di "{marker}"', ""])
    return run_stata_case(do, marker)["e"]


def _check_fit(result, ref, code):
    fit = result.fit
    assert fit.converged and ref[f"{code}_converged"] == 1
    assert fit.model_test == ("LR chi2" if ref[f"{code}_lr"] else "Wald chi2")
    assert fit.df_model == fit.model_df_num == ref[f"{code}_df_m"]
    assert fit.rank == ref[f"{code}_rank"]
    assert result.sample.nobs == ref[f"{code}_N"]
    assert fit.f_stat == fit.model_stat
    assert fit.f_pvalue == fit.model_pvalue
    fields = {"ll": fit.ll, "chi2": fit.model_stat, "p": fit.model_pvalue}
    assert (fit.pseudo_r2 is None) == bool(ref[f"{code}_missing_r2"])
    if fit.pseudo_r2 is not None:
        fields["r2_p"] = fit.pseudo_r2
    assert [c.name for c in result.coefficients] == (["x", "_cons"] if result.model.has_constant else ["x"])
    for row in result.coefficients:
        fields["b" + row.name] = row.beta
        fields["se" + row.name] = row.std_err
        fields["z" + row.name] = row.t_stat
        fields["p" + row.name] = row.p_value
        fields["lo" + row.name] = row.ci_low
        fields["hi" + row.name] = row.ci_high
    for i, values in enumerate(result.variance.values):
        for j, value in enumerate(values):
            fields[f"V{i}_{j}"] = value
    for field, value in fields.items():
        assert_stata_close(value, ref[f"{code}_{field}"], name=f"{code} {field}")


def _fit_fields(noconstant):
    fields = {key: f"e({key})" for key in ("N", "rank", "df_m", "ll", "chi2", "p", "converged")}
    fields.update(lr='(e(chi2type) == "LR")', missing_r2="missing(e(r2_p))", bx="_b[x]", sex="_se[x]")
    if not noconstant:
        fields.update(r2_p="e(r2_p)", b_cons="_b[_cons]", se_cons="_se[_cons]")
    size = 1 if noconstant else 2
    for j, name in enumerate(["x", "_cons"][:size], start=1):
        for i, field in enumerate(["z", "p", "lo", "hi"], start=3):
            fields[field + name] = f"C[{i},{j}]"
    fields.update({f"V{i}_{j}": f"el(e(V),{i + 1},{j + 1})" for i in range(size) for j in range(size)})
    return fields


def test_glm_model_inference(stata_path):
    """Compare LR/Wald selection, pseudo-R2, p-values, b and VCE on both sample types."""
    commands, cases = [], []
    for source, data, models in _samples():
        path = write_case_data(data, f"public_glm_{source}")
        commands.append(f'use "{path.as_posix()}", clear')
        for wrapper, _, outcome in models:
            for vce in ["ols", "robust", "cluster"] if source == "synthetic" else ["ols"]:
                for nc in [False, True]:
                    prefix = f"{source}_{wrapper.__name__}_{vce}_{int(nc)}"
                    options = {"ols": "", "robust": "vce(robust)", "cluster": "vce(cluster firm)"}[vce]
                    command = f"{wrapper.__name__} {outcome} x, {options} {'noconstant' if nc else ''}"
                    commands.extend([command, "matrix C=r(table)"])
                    commands.extend(_dump(prefix, _fit_fields(nc)))
                    cases.append((prefix, data, wrapper, outcome, vce, nc))
    ref = _reference(commands, "STATAFLOW_GLM_INFERENCE_OK")
    for prefix, data, wrapper, outcome, vce, nc in cases:
        result = wrapper(data, outcome, ["x"], noconstant=nc, vce=vce, cluster="firm" if vce == "cluster" else None)
        _check_fit(result, ref, prefix)


def test_poisson_large_counts(stata_path):
    """Poisson fit on a sample whose average count is close to 200."""
    data = _sample()
    path = write_case_data(data, "public_glm_large_counts")
    commands = [
        f'use "{path.as_posix()}", clear',
        "poisson big x",
        "matrix C=r(table)",
        *_dump("large", _fit_fields(False)),
    ]
    ref = _reference(commands, "STATAFLOW_POISSON_LARGE_COUNTS_OK")
    _check_fit(poisson(data, "big", ["x"]), ref, "large")


def test_glm_core_normalized_weights(stata_path):
    """Compare core prior weights to importance weights scaled to sum to N."""
    commands, cases = [], []
    for source, data, models in _samples():
        data["w"] = 1 + 0.5 * np.sign(np.arange(len(data)) - (len(data) - 1) / 2)
        path = write_case_data(data, f"public_weighted_glm_{source}")
        commands.append(f'use "{path.as_posix()}", clear')
        for wrapper, estimator, outcome in models:
            commands.extend(
                [
                    f"quietly summarize w if !missing({outcome},x), meanonly",
                    "generate double normalized=w/r(mean)",
                ]
            )
            options = {"ols": "", "robust": "vce(robust)"}
            if source == "synthetic":
                options["cluster"] = "vce(cluster firm)"
            for vce, option in options.items():
                prefix = f"{source}_{wrapper.__name__}_{vce}"
                commands.append(f"{wrapper.__name__} {outcome} x [iw=normalized], {option} {_PRECISE}")
                commands.append("matrix C=r(table)")
                commands.extend(_dump(prefix, _fit_fields(False)))
                if source == "ships":
                    commands.extend(
                        [
                            "generate byte used=e(sample)",
                            *_dump(prefix, {f"in{i}": f"used[{i + 1}]" for i in range(len(data))}),
                            "drop used",
                        ]
                    )
                cases.append((prefix, data, estimator, outcome, vce))
            commands.append("drop normalized")
    ref = _reference(commands, "STATAFLOW_GLM_CORE_WEIGHTS_OK")
    for prefix, data, estimator, outcome, vce in cases:
        model = estimator(data, outcome, ["x"], weights=2 * data.w.to_numpy(), tol=1e-12)
        result = model.fit(vce=vce, cluster="firm" if vce == "cluster" else None)
        _check_fit(result, ref, prefix)
        if prefix.startswith("ships_"):
            assert result.sample.sample_mask == [bool(ref[f"{prefix}_in{i}"]) for i in range(len(data))]


def test_glm_transformed_inference(stata_path):
    """Check each OR/IRR row in r(table), original e(V), and predictions."""
    commands, cases = [], []
    for source, data, models in _samples():
        path = write_case_data(data, f"public_eform_{source}")
        commands.append(f'use "{path.as_posix()}", clear')
        for wrapper, _, outcome in models:
            if wrapper is probit:
                continue
            option = "or" if wrapper is logit else "irr"
            prefix = f"{source}_{option}"
            commands.extend(
                [
                    f"{wrapper.__name__} {outcome} x i.g, {option} vce(robust) {_PRECISE}",
                    "matrix M=r(table)",
                    "matrix V=e(V)",
                ]
            )
            fields = {}
            for i in range(5):
                for j in range(5):
                    fields[f"V{i}_{j}"] = f"V[{i + 1},{j + 1}]"
                for k in range(1, 7):
                    expr = f"M[{k},{i + 1}]"
                    fields[f"row{i}_{k}"] = f"missing({expr})" if i == 1 and k > 1 else expr
            commands.extend(_dump(prefix, fields))
            commands.extend(
                [
                    "predict double fitted if e(sample), xb",
                    "predict double response if e(sample)",
                    "quietly summarize fitted",
                ]
            )
            commands.extend(_dump(prefix, {"xb": "r(mean)"}))
            commands.extend(["quietly summarize response", *_dump(prefix, {"mu": "r(mean)"}), "drop fitted response"])
            cases.append((prefix, data, wrapper, outcome, option))
    ref = _reference(commands, "STATAFLOW_GLM_EFORM_OK")
    for prefix, data, wrapper, outcome, option in cases:
        kwargs = {"or_": True} if option == "or" else {"irr": True}
        result = wrapper(data, outcome, ["x", "i.g"], vce="robust", **kwargs)
        assert result.variance.row_names == ["x", "0b.g", "1.g", "2.g", "_cons"]
        values = {"xb": result.predict().mean(), "mu": result.predict(type="mu").mean()}
        for i, row in enumerate(result.coefficients):
            for j, value in enumerate(result.variance.values[i]):
                values[f"V{i}_{j}"] = value
            fields = (row.beta, row.std_err, row.t_stat, row.p_value, row.ci_low, row.ci_high)
            for k, value in enumerate(fields, start=1):
                values[f"row{i}_{k}"] = float(pd.isna(value)) if i == 1 and k > 1 else value
        for field, value in values.items():
            assert_stata_close(value, ref[f"{prefix}_{field}"], name=f"{prefix} {field}")


def test_glm_factor_margins(stata_path):
    """Compare effects, delta-method SEs and inference for each non-base term."""
    commands, cases = [], []
    for source, data, models in _samples():
        path = write_case_data(data, f"public_margins_{source}")
        commands.append(f'use "{path.as_posix()}", clear')
        designs = {"i.g##c.x": ["1.g", "2.g", "x"]}
        if source == "synthetic":
            designs["ib1.g##i.h"] = ["0.g", "2.g", "1.h"]
        for wrapper, estimator, outcome in models:
            for i, (design, terms) in enumerate(designs.items()):
                prefix = f"{source}_{wrapper.__name__}_{i}"
                commands.append(f"{wrapper.__name__} {outcome} {design}, vce(robust) {_PRECISE}")
                commands.extend(_dump(prefix, {"N": "e(N)"}))
                for mode in ("dydx", "atmeans"):
                    commands.extend([f"margins, dydx(*) {'atmeans' if mode == 'atmeans' else ''}", "matrix M=r(table)"])
                    for j, name in enumerate(terms):
                        fields = {f"v{k}": f'M[{k},colnumb(M,"{name}")]' for k in range(1, 7)}
                        commands.extend(_dump(f"{prefix}_{mode}_{j}", fields))
                cases.append((prefix, data, wrapper, estimator, outcome, design, terms))
    ref = _reference(commands, "STATAFLOW_GLM_FACTOR_MARGINS_OK")
    for prefix, data, wrapper, estimator, outcome, design, terms in cases:
        expanded, columns = expand_factor_terms(data, [design], screen_vars=[outcome])
        model = estimator(expanded, outcome, columns, tol=1e-12)
        model.fit(vce="robust")
        result = wrapper(data, outcome, [design], vce="robust")
        for api, fitted in (("core", model), ("wrapper", result)):
            for mode in ("dydx", "atmeans"):
                margins = fitted.margins(type=mode)
                assert margins.nobs == ref[f"{prefix}_N"]
                assert list(margins.params) == terms
                for j, name in enumerate(terms):
                    expected = [ref[f"{prefix}_{mode}_{j}_v{k}"] for k in range(1, 7)]
                    values = [
                        margins.params[name],
                        margins.bse[name],
                        margins.tvalues[name],
                        margins.pvalues[name],
                        *margins.conf_int[name],
                    ]
                    assert_stata_close(values, expected, name=f"{prefix} {mode} {name} {api}")
