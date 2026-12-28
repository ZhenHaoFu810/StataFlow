"""Stata 17 field-level checks of IV inference on synthetic and public Card data."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stataflow.compat.stata import ivreghdfe, ivregress_2sls
from stataflow.estimators._stock_yogo import stock_yogo_critical_values
from tests.stata_validation.test_utils import PROJECT_ROOT, run_stata_case, tolerance_close, write_case_data
from tests.test_iv_inference import _iv_panel, _iv_sample, _multiple_endogenous_sample, _two_way_sample

pytestmark = pytest.mark.stata


def _data(sample):
    if sample == "synthetic":
        return _iv_sample()
    # Use age for grouping and black as a control. Experience is collinear
    # with schooling after absorbing age in this dataset.
    mapping = {"lwage": "y", "educ": "x", "black": "w", "nearc4": "z", "nearc2": "q", "age": "g"}
    path = PROJECT_ROOT / "research" / "data" / "public" / "iv" / "card.csv"
    return pd.read_csv(path, usecols=list(mapping)).rename(columns=mapping)


def _reference(data, case, commands):
    path = write_case_data(data, f"public_iv_{case}")
    marker = f"STATAFLOW_IV_{case.upper()}_OK"
    do = [
        "version 17",
        "clear all",
        "set more off",
        "set linesize 240",
        f'use "{path.as_posix()}", clear',
        *commands,
        f'display "{marker}"',
    ]
    result = run_stata_case("\n".join(do) + "\n", marker)
    for line in result["log"].splitlines():
        if line.startswith("E_"):
            assert line.partition("=")[2].strip() != ".", f"Unexpected missing Stata reference: {line}"
    return result["e"]


def _dump(prefix, **fields):
    return [f'display "E_{prefix}_{key}=" %24.16e {expr}' for key, expr in fields.items()]


def _table(prefix, names):
    lines = ["matrix T = r(table)", "matrix V = e(V)"]
    for i, name in enumerate(names, 1):
        for j, key in enumerate(("beta", "std_err", "t_stat", "p_value", "ci_low", "ci_high"), 1):
            lines += _dump(prefix, **{f"{name}_{key}": f"T[{j},{i}]"})
        for j, other in enumerate(names, 1):
            lines += _dump(prefix, **{f"cov_{name}_{other}": f"V[{i},{j}]"})
    return lines


def _check(ref, prefix, **values):
    for field, value in values.items():
        key = f"{prefix}_{field}"
        ok, message = tolerance_close(value, ref[key], atol=0, name=key)
        assert ok, message
        if ref[key] != 0:
            assert abs(value / ref[key] - 1) < 1e-6, message


def _check_table(ref, prefix, result, names):
    assert set(result.variance.row_names) == set(names)
    for row in result.coefficients:
        for key in ("beta", "std_err", "t_stat", "p_value", "ci_low", "ci_high"):
            _check(ref, prefix, **{f"{row.name}_{key}": getattr(row, key)})
    for i, name in enumerate(result.variance.row_names):
        for j, other in enumerate(result.variance.row_names):
            _check(ref, prefix, **{f"cov_{name}_{other}": result.variance.values[i][j]})


def _stage_fields(prefix, endogenous):
    lines = ["estat firststage, all", "matrix S = r(singleresults)", "matrix M = r(multiresults)"]
    for i, name in enumerate(endogenous, 1):
        lines += _dump(
            f"{prefix}_{name}",
            partial_r2=f"S[{i},3]",
            f_stat=f"S[{i},4]",
            df=f"S[{i},5]",
            df_r=f"S[{i},6]",
            f_pvalue=f"S[{i},7]",
            shea_r2=f"M[{i},1]",
        )
    return lines


def _check_stage(ref, prefix, result):
    for name, stage in result.first_stage.items():
        fields = ("partial_r2", "f_stat", "df", "df_r", "f_pvalue", "shea_r2")
        _check(ref, f"{prefix}_{name}", **{k: stage[k] for k in fields})


@pytest.mark.parametrize("sample", ["synthetic", "card"])
def test_ivregress_inference(stata_path, sample):
    """Compare both stages, overidentification, and the effect of the first option."""
    data = _data(sample)
    names = ["x", "w", "_cons"]
    modes = {"ols": "unadjusted", "robust": "robust", "cluster": "cluster g"}
    commands = []
    for mode, option in modes.items():
        command = f"ivregress 2sls y w (x=z q), vce({option})"
        commands += [command, *_dump(mode, plain="e(chi2)"), command + " first", *_table(mode, names)]
        commands += _dump(
            mode,
            n="e(N)",
            chi2="e(chi2)",
            p="chi2tail(e(df_m), e(chi2))",
            df="e(df_m)",
            rmse="e(rmse)",
            rss="e(rss)",
            r2_missing="missing(e(r2))",
            rank="e(rank)",
        )
        if sample == "synthetic":
            commands += _dump(mode, r2="e(r2)", r2_adj="e(r2_a)")
        commands += _stage_fields(mode, ["x"]) + _dump(mode, first_r2="S[1,1]")
        if mode == "cluster":
            commands += ["capture noisily estat overid", *_dump(mode, rc="_rc")]
        else:
            stat = "sargan" if mode == "ols" else "score"
            commands += ["estat overid", *_dump(mode, stat=f"r({stat})", stat_p=f"r(p_{stat})", stat_df="r(df)")]
            if mode == "ols":
                commands += _dump(mode, basmann="r(basmann)", basmann_p="r(p_basmann)")
    commands += [
        "ivregress 2sls y w (x=z q), noconstant vce(robust)",
        *_dump("nc", chi2_missing="missing(e(chi2))", r2_missing="missing(e(r2))"),
        *_stage_fields("nc", ["x"]),
        "estat overid",
        *_dump("nc", score="r(score)"),
    ]
    ref = _reference(data, f"inference_{sample}", commands)
    for mode in modes:
        options = dict(vce=mode, cluster="g" if mode == "cluster" else None)
        args = (data, "y", ["w"], ["x"], ["z", "q"])
        plain = ivregress_2sls(*args, **options)
        result = ivregress_2sls(*args, first=True, **options)
        fit, iv = result.fit, result.iv
        _check_table(ref, mode, result, names)
        _check(
            ref,
            mode,
            n=result.sample.nobs,
            plain=plain.fit.model_stat,
            chi2=fit.model_stat,
            p=fit.model_pvalue,
            df=fit.model_df_num,
            rmse=fit.rmse,
            rss=fit.rss,
            rank=fit.rank,
            first_r2=result.first_stage["x"]["r2"],
            r2_missing=int(fit.r2 is None),
        )
        assert fit == plain.fit and fit.model_test == "Wald chi2"
        if sample == "synthetic":
            _check(ref, mode, r2=fit.r2, r2_adj=fit.r2_adj)
        _check_stage(ref, mode, result)
        if mode == "cluster":
            assert ref["cluster_rc"] == 498
            assert iv.overidentification_stat is None
            assert any("estat overid" in warning for warning in result.diagnostics.warnings)
        else:
            _check(
                ref,
                mode,
                stat=iv.overidentification_stat,
                stat_p=iv.overidentification_pvalue,
                stat_df=iv.overidentification_df,
            )
            if mode == "ols":
                _check(ref, mode, basmann=iv.basmann_stat, basmann_p=iv.basmann_pvalue)
    nc = ivregress_2sls(data, "y", ["w"], ["x"], ["z", "q"], first=True, vce="robust", noconstant=True)
    _check(
        ref,
        "nc",
        chi2_missing=int(nc.fit.model_stat is None),
        r2_missing=int(nc.fit.r2 is None),
        score=nc.iv.overidentification_stat,
    )
    _check_stage(ref, "nc", nc)


def test_ivregress_multiple_endogenous(stata_path):
    """Exercise multi-dimensional robust score and Shea's partial R-squared."""
    data = _multiple_endogenous_sample()
    commands = [
        "ivregress 2sls y w (x u=z q j v), vce(robust)",
        *_dump("multi", chi2="e(chi2)"),
        *_stage_fields("multi", ["x", "u"]),
        "estat overid",
        *_dump("multi", score="r(score)", score_p="r(p_score)", df="r(df)"),
    ]
    ref = _reference(data, "multi", commands)
    result = ivregress_2sls(data, "y", ["w"], ["x", "u"], ["z", "q", "j", "v"], first=True, vce="robust")
    assert set(result.first_stage) == {"x", "u"}
    _check_stage(ref, "multi", result)
    _check(
        ref,
        "multi",
        chi2=result.fit.model_stat,
        score=result.iv.overidentification_stat,
        score_p=result.iv.overidentification_pvalue,
        df=result.iv.overidentification_df,
    )


def _absorbed_fields(prefix, command, names, endogenous):
    # The community command does not leave r(table) populated after first.
    commands = [command, *_table(prefix, names), command + " first"]
    commands += _dump(
        prefix,
        n="e(N)",
        f="e(F)",
        fp="e(Fp)",
        df="e(df_r)",
        df_a="e(df_a)",
        rss="e(rss)",
        rmse="e(rmse)",
        r2="e(r2)",
        r2_adj="e(r2_a)",
        j="e(j)",
        jp="e(jp)",
        jdf="e(jdf)",
        idstat="e(idstat)",
        idp="e(idp)",
        iddf="e(iddf)",
        widstat="e(widstat)",
    )
    commands += ["matrix S = e(first)"]
    for i, name in enumerate(endogenous, 1):
        commands += _dump(
            f"{prefix}_{name}",
            shea_r2=f"S[2,{i}]",
            partial_r2=f"S[3,{i}]",
            f_stat=f"S[4,{i}]",
            df=f"S[5,{i}]",
            df_r=f"S[6,{i}]",
            f_pvalue=f"S[7,{i}]",
        )
    return commands


def _check_absorbed(ref, prefix, result, names, endogenous):
    _check_table(ref, prefix, result, names)
    assert set(result.first_stage) == set(endogenous)
    _check_stage(ref, prefix, result)
    fit, iv = result.fit, result.iv
    assert iv.overidentification_label == ("Sargan" if result.model.vcetype == "ols" else "Hansen J")
    _check(
        ref,
        prefix,
        n=result.sample.nobs,
        f=fit.f_stat,
        fp=fit.f_pvalue,
        df=fit.df_resid,
        df_a=fit.df_a,
        rss=fit.rss,
        rmse=fit.rmse,
        r2=fit.r2,
        r2_adj=fit.r2_adj,
        j=iv.overidentification_stat,
        jp=iv.overidentification_pvalue,
        jdf=iv.overidentification_df,
        idstat=iv.underidentification_stat,
        idp=iv.underidentification_pvalue,
        iddf=iv.underidentification_df,
        widstat=iv.weak_identification_stat,
    )


@pytest.mark.parametrize("sample", ["synthetic", "card"])
def test_ivreghdfe_gmm_inference(stata_path, require_ado, sample):
    """Check absorbed two-step GMM covariance and distinguish Sargan from Hansen J."""
    require_ado("ivreghdfe")
    data = _data(sample)
    names = ["x", "w"]
    commands = ["which ivreghdfe"]
    for mode, option in (("ols", ""), ("robust", "robust"), ("cluster", "cluster(g)")):
        command = f"ivreghdfe y w (x=z q), absorb(g) gmm2s {option}"
        commands += _absorbed_fields(mode, command, names, ["x"])
        commands += [
            f"predict double se_{mode}, stdp",
            f"predict double xb_{mode}, xb",
            *_dump(mode, stdp=f"se_{mode}[1]", xb=f"xb_{mode}[1]"),
        ]
    ref = _reference(data, f"gmm_{sample}", commands)
    for mode in ("ols", "robust", "cluster"):
        result = ivreghdfe(
            data,
            "y",
            ["w"],
            ["x"],
            ["z", "q"],
            absorb="g",
            vce=mode,
            cluster="g" if mode == "cluster" else None,
            estimator="gmm2s",
            first=True,
        )
        _check_absorbed(ref, mode, result, names, ["x"])
        _check(ref, mode, stdp=result.predict(type="stdp")[0], xb=result.predict(type="xb")[0])


def test_ivreghdfe_rank_and_cluster_corrections(stata_path, require_ado):
    """Exercise multiple endogenous variables and non-nested cluster corrections."""
    require_ado("ivreghdfe")
    data = _multiple_endogenous_sample()
    commands = ["which ivreghdfe", "which ranktest"]
    cases = []
    for estimator, endogenous, instruments in (
        ("2sls", ["x", "u"], ["z", "q", "j", "v"]),
        ("gmm2s", ["x"], ["z", "q", "j"]),
        ("liml", ["x"], ["z", "q", "j"]),
    ):
        method = "" if estimator == "2sls" else estimator
        for mode, option, cluster in (
            ("ols", "", None),
            ("robust", "robust", None),
            ("cluster", "cluster(g)", "g"),
            ("cluster", "cluster(h)", "h"),
        ):
            prefix = f"case{len(cases)}"
            command = f"ivreghdfe y w ({' '.join(endogenous)}={' '.join(instruments)}), absorb(g) {method} {option}"
            commands += _absorbed_fields(prefix, command, [*endogenous, "w"], endogenous)
            cases.append((prefix, estimator, endogenous, instruments, mode, cluster))
    ref = _reference(data, "absorbed_rank", commands)
    for prefix, estimator, endogenous, instruments, mode, cluster in cases:
        result = ivreghdfe(
            data,
            "y",
            ["w"],
            endogenous,
            instruments,
            absorb="g",
            vce=mode,
            cluster=cluster,
            estimator=estimator,
            first=True,
        )
        _check_absorbed(ref, prefix, result, [*endogenous, "w"], endogenous)


def test_ivreghdfe_card_three_clusters(stata_path, require_ado):
    """Three clusters identify two restrictions for the six-slope model test."""
    require_ado("ivreghdfe")
    data = pd.read_csv(PROJECT_ROOT / "research" / "data" / "public" / "iv" / "card.csv")
    data["age_group"] = (data.age // 5).astype(int)
    controls = ["exper", "expersq", "black", "south", "smsa"]
    command = "ivreghdfe lwage exper expersq black south smsa (educ=nearc4), absorb(age_group) cluster(age_group)"
    ref = _reference(
        data,
        "card_three_clusters",
        [
            "which ivreghdfe",
            command,
            *_table("small", ["educ", *controls]),
            command + " first",
            *_dump("small", f="e(F)", fp="e(Fp)", df="e(Fdf1)", df_r="e(Fdf2)", rank="e(rankV)", weak="e(widstat)"),
        ],
    )
    result = ivreghdfe(
        data,
        "lwage",
        controls,
        ["educ"],
        ["nearc4"],
        absorb="age_group",
        vce="cluster age_group",
        first=True,
    )
    _check_table(ref, "small", result, ["educ", *controls])
    _check(
        ref,
        "small",
        f=result.fit.f_stat,
        fp=result.fit.f_pvalue,
        df=result.fit.model_df_num,
        df_r=result.fit.model_df_den,
        rank=result.fit.rank,
        weak=result.iv.weak_identification_stat,
    )


def test_stock_yogo_size_critical_values(stata_path, require_ado):
    """Compare every supported size cutoff with the ivreg2 lookup used by ivreghdfe."""
    require_ado("ivreghdfe")
    commands = ["which ivreghdfe", "quietly ivreghdfe y w (x=z q), absorb(g)"]
    for model, first_code in (("2sls", 5), ("liml", 17)):
        for code, pct in enumerate((10, 15, 20, 25), first_code):
            commands.append(f'mata: s_cdsy("CV", {code})')
            for p in (1, 2):
                for q in range(p, 11):
                    commands += _dump(f"cv_{model}_{p}_{q}", **{str(pct): f"CV[{q},{p}]"})
    ref = _reference(_iv_sample(), "stock_yogo", commands)
    for model in ("2sls", "liml"):
        for p in (1, 2):
            for q in range(p, 11):
                values = stock_yogo_critical_values(model, p, q)
                _check(ref, f"cv_{model}_{p}_{q}", **{key.rstrip("%"): value for key, value in values.items()})


def test_ivreghdfe_two_fixed_effects(stata_path, require_ado):
    """Check one and two-way clustering on the same two-way within transformation."""
    require_ado("ivreghdfe")
    data = _iv_panel()
    commands = ["which ivreghdfe"]
    cases = (
        ("robust", "robust", None),
        ("nested", "cluster(g)", "g"),
        ("twoway", "cluster(g year)", ["g", "year"]),
    )
    for prefix, option, _ in cases:
        command = f"ivreghdfe y w (x=z q), absorb(g year) {option}"
        commands += _absorbed_fields(prefix, command, ["x", "w"], ["x"])
    ref = _reference(data, "two_fe", commands)
    for prefix, _, cluster in cases:
        result = ivreghdfe(
            data,
            "y",
            ["w"],
            ["x"],
            ["z", "q"],
            absorb=["g", "year"],
            vce="cluster" if cluster else "robust",
            cluster=cluster,
            first=True,
        )
        _check_absorbed(ref, prefix, result, ["x", "w"], ["x"])


def test_iv_scale_and_identification(stata_path, require_ado):
    """Verify units, variable roles and the omitted coefficient under exact underidentification."""
    require_ado("ivreghdfe")
    data = _iv_sample()
    data["v"] = data.x * 1e8
    data["t"] = data.z * 1e8
    design = np.column_stack([data.w, data.z, data.q, np.ones(len(data))])
    data["orthogonal"] = data.x - design @ np.linalg.lstsq(design, data.x, rcond=None)[0]
    commands = ["which ivreghdfe"]
    cases = (("v", "z"), ("x", "t"))
    for i, (x, z) in enumerate(cases):
        commands += [
            f"ivregress 2sls y w ({x}={z} q), vce(robust)",
            *_table(f"iv{i}", [x, "w", "_cons"]),
            *_dump(f"iv{i}", rank="e(rank)", stat="e(chi2)"),
            *_stage_fields(f"iv{i}", [x]),
        ]
        commands += _absorbed_fields(f"hd{i}", f"ivreghdfe y w ({x}={z} q), absorb(g) robust", [x, "w"], [x]) + _dump(
            f"hd{i}", rank="e(rankV)"
        )
    commands += [
        "capture noisily ivregress 2sls y w (x=z x)",
        *_dump("roles", rc="_rc"),
        "ivregress 2sls y w (x=z w)",
        *_table("duplicate", ["x", "w", "_cons"]),
        "ivregress 2sls y w (orthogonal=z q), vce(robust)",
        *_dump("omitted", coefficient="_b[orthogonal]", rank="e(rank)"),
    ]
    ref = _reference(data, "scale_and_roles", commands)
    for i, (x, z) in enumerate(cases):
        args = (data, "y", ["w"], [x], [z, "q"])
        iv = ivregress_2sls(*args, vce="robust", first=True)
        _check_table(ref, f"iv{i}", iv, [x, "w", "_cons"])
        _check(ref, f"iv{i}", rank=iv.fit.rank, stat=iv.fit.model_stat)
        _check_stage(ref, f"iv{i}", iv)
        hd = ivreghdfe(*args, absorb="g", vce="robust", first=True)
        _check_absorbed(ref, f"hd{i}", hd, [x, "w"], [x])
        _check(ref, f"hd{i}", rank=hd.fit.rank)
    assert ref["roles_rc"] == 498
    with pytest.raises(ValueError, match="endogenous"):
        ivregress_2sls(data, "y", ["w"], ["x"], ["z", "x"])
    duplicate = ivregress_2sls(data, "y", ["w"], ["x"], ["z", "w"])
    _check_table(ref, "duplicate", duplicate, ["x", "w", "_cons"])
    assert ref["omitted_coefficient"] == 0 and ref["omitted_rank"] == 2
    with pytest.raises(ValueError, match="Underidentified"):
        ivregress_2sls(data, "y", ["w"], ["orthogonal"], ["z", "q"], vce="robust")


def test_ivreghdfe_indefinite_two_way_covariance(stata_path, require_ado):
    """Compare Stata's dropped restrictions, unavailable tests, and GMM rank errors."""
    require_ado("ivreghdfe")
    seeds = (3, 9, 11, 22, 33, 36)
    data = pd.concat([_two_way_sample(i).assign(caseid=float(i)) for i in seeds], ignore_index=True)
    commands = ["which ivreghdfe", "which ranktest"]
    for i in seeds:
        command = f"ivreghdfe y w (x=z q) if caseid=={i}, absorb(g) cluster(h year)"
        commands += [command + " first", "matrix A=e(first)", "matrix V=e(V)"]
        commands += _dump(
            f"s{i}",
            lm="e(idstat)",
            weak="e(widstat)",
            f="e(F)",
            rank="e(rankV)",
            vxx="V[1,1]",
            vxw="V[1,2]",
            vww="V[2,2]",
            j_missing="missing(e(j))",
            j="cond(missing(e(j)),0,e(j))",
            first_missing="missing(A[4,1])",
            first="cond(missing(A[4,1]),0,A[4,1])",
        )
        commands += ["capture noisily " + command + " gmm2s", *_dump(f"s{i}", rc="_rc")]
    ref = _reference(data, "two_way_rank", commands)
    for i in seeds:
        args = (_two_way_sample(i), "y", ["w"], ["x"], ["z", "q"])
        options = dict(absorb="g", vce="cluster", cluster=["h", "year"])
        result = ivreghdfe(*args, **options, first=True)
        V = pd.DataFrame(result.variance.values, index=result.variance.row_names, columns=result.variance.row_names)
        first = result.first_stage["x"]["f_stat"]
        j = result.iv.overidentification_stat
        _check(
            ref,
            f"s{i}",
            lm=result.idstat,
            weak=result.widstat,
            f=result.fit.f_stat,
            rank=result.fit.rank,
            vxx=V.at["x", "x"],
            vxw=V.at["x", "w"],
            vww=V.at["w", "w"],
            j_missing=int(j is None),
            j=0 if j is None else j,
            first_missing=int(first is None),
            first=0 if first is None else first,
        )
        if ref[f"s{i}_rc"] == 506:
            with pytest.raises(ValueError, match="GMM"):
                ivreghdfe(*args, **options, estimator="gmm2s")
        else:
            assert ref[f"s{i}_rc"] == 0
            assert ivreghdfe(*args, **options, estimator="gmm2s").iv.overidentification_stat == pytest.approx(j)
