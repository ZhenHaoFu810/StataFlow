"""Postestimation helpers for predict, margins, and estat."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import numpy as np
import pandas as pd
from scipy.special import expit, ndtr
from scipy.stats import norm as norm_dist
from scipy.stats import t as t_dist

from stataflow._factor_design import unsupported_contrasts


def _build_design_matrix(df: pd.DataFrame, x_vars: list[str], add_constant: bool) -> np.ndarray:
    """Build design matrix from dataframe."""
    cols = [df[v].values.astype(np.float64) for v in x_vars]
    if add_constant:
        cols.append(np.ones(len(df)))
    return np.column_stack(cols)


def predict_xb(beta: np.ndarray, X: np.ndarray) -> np.ndarray:
    """Linear predictor xb = X @ beta."""
    return np.asarray(X @ beta)


def predict_residuals(y: np.ndarray, xb: np.ndarray) -> np.ndarray:
    """Residuals = y - xb."""
    return np.asarray(y - xb)


def estat_summarize(
    result: Any, data: pd.DataFrame, variables: list[str] | None = None, dep_var: str | None = None
) -> dict[str, dict[str, float]]:
    """
    Post-estimation summary statistics aligned with Stata ``estat summarize``.

    Parameters
    ----------
    result : ResultSchema
        Fitted result object with ``sample.sample_mask`` attribute.
    data : pd.DataFrame
        Original dataframe.
    variables : list[str], optional
        Variables to summarize. Defaults to dependent variable + all regressors.
    dep_var : str, optional
        Name of the dependent variable. If provided and not already in variables, prepended.

    Returns
    -------
    dict mapping variable name to {'N', 'mean', 'sd', 'min', 'max'}.
    """
    mask = getattr(getattr(result, "sample", None), "sample_mask", None)
    if mask is None:
        mask = pd.Series(True, index=data.index)

    if variables is None:
        # Extract variable names from coefficients list
        coefs = getattr(result, "coefficients", [])
        variables = [c.name for c in coefs if c.name != "_cons"]

    if dep_var is not None and dep_var not in variables:
        variables = [dep_var] + variables

    summary: dict[str, dict[str, float]] = {}
    for var in variables:
        if var not in data.columns:
            continue
        vals = data.loc[mask, var].dropna()
        if len(vals) == 0:
            continue
        summary[var] = {
            "N": float(len(vals)),
            "mean": float(vals.mean()),
            "sd": float(vals.std(ddof=1)),
            "min": float(vals.min()),
            "max": float(vals.max()),
        }
    return summary


def estat_vce(result: Any) -> np.ndarray | None:
    """
    Return the variance-covariance matrix of reported coefficients.
    Aligned with Stata ``estat vce``.
    """
    variance = getattr(result, "variance", None)
    if variance is None:
        return None
    values = getattr(variance, "values", None)
    if values is None:
        return None
    return np.asarray(values)


def estat_ic(result: Any) -> dict[str, float]:
    """
    Information criteria aligned with Stata ``estat ic``.

    Returns AIC and BIC. For models without log-likelihood, returns empty dict.
    """
    ll = getattr(getattr(result, "fit", None), "ll", None)
    if ll is None or np.isnan(ll):
        return {}

    nobs = getattr(getattr(result, "sample", None), "nobs", 0)
    df_model = getattr(getattr(result, "fit", None), "df_model", 0)
    # Stata counts k = df_model + 1 when constant is present
    # For GLM, df_model already excludes constant; add 1 if has_constant
    has_constant = getattr(getattr(result, "fit", None), "has_constant", None)
    if has_constant is None:
        has_constant = getattr(getattr(result, "model", None), "has_constant", False)
    k = df_model + (1 if has_constant else 0)

    aic = -2.0 * ll + 2.0 * k
    bic = -2.0 * ll + k * np.log(nobs)
    return {
        "N": float(nobs),
        "ll": float(ll),
        "k": float(k),
        "aic": float(aic),
        "bic": float(bic),
    }


def margins_ame_linear(beta: np.ndarray) -> np.ndarray:
    """AME for linear model: just beta."""
    return beta.copy()


def _glm_link(eta: np.ndarray, family: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return the inverse link and its first two derivatives."""
    if family == "linear":
        return eta, np.ones_like(eta), np.zeros_like(eta)
    if family == "logit":
        mu = expit(eta)
        first = mu * (1 - mu)
        return mu, first, first * (1 - 2 * mu)
    if family == "probit":
        first = norm_dist.pdf(eta)
        return ndtr(eta), first, -eta * first
    if family == "poisson":
        mu = np.exp(eta)
        return mu, mu, mu
    raise ValueError(f"Unknown GLM family: {family}")


def _glm_derivatives(
    beta: np.ndarray, X: np.ndarray, first: np.ndarray, second: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Continuous-column effects and their derivatives with respect to beta."""
    scale = first.mean()
    jacobian = np.outer(beta, second @ X / len(X)) + scale * np.eye(len(beta))
    return beta * scale, jacobian


def margins_ame_logit(beta: np.ndarray, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """AME and Jacobian for logit."""
    return _glm_derivatives(beta, X, *_glm_link(X @ beta, "logit")[1:])


def margins_mem_logit(beta: np.ndarray, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """MEM and Jacobian for logit."""
    return margins_ame_logit(beta, X.mean(axis=0, keepdims=True))


def margins_ame_probit(beta: np.ndarray, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """AME and Jacobian for probit."""
    return _glm_derivatives(beta, X, *_glm_link(X @ beta, "probit")[1:])


def margins_mem_probit(beta: np.ndarray, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """MEM and Jacobian for probit."""
    return margins_ame_probit(beta, X.mean(axis=0, keepdims=True))


def margins_ame_poisson(beta: np.ndarray, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """AME and Jacobian for Poisson."""
    return _glm_derivatives(beta, X, *_glm_link(X @ beta, "poisson")[1:])


def margins_mem_poisson(beta: np.ndarray, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """MEM and Jacobian for Poisson."""
    return margins_ame_poisson(beta, X.mean(axis=0, keepdims=True))


def _set_products(X: np.ndarray, products: dict[int, tuple[int, int]]) -> None:
    """Recompute interaction columns after changing or averaging main effects."""
    for column, (left, right) in products.items():
        X[:, column] = X[:, left] * X[:, right]


def _discrete_changes(
    beta: np.ndarray,
    X: np.ndarray,
    effects: np.ndarray,
    jacobian: np.ndarray,
    groups: list[list[int]],
    products: dict[int, tuple[int, int]],
    response: Callable[[np.ndarray], tuple[np.ndarray, np.ndarray]],
) -> None:
    """Contrast each active level with a common reference and update its gradient."""
    for group in groups:
        baseline = X.copy()
        baseline[:, group] = 0.0
        _set_products(baseline, products)
        mu0, first0 = response(baseline @ beta)
        gradient0 = first0 @ baseline
        for index in group:
            alternative = baseline.copy()
            alternative[:, index] = 1.0
            _set_products(alternative, products)
            mu1, first1 = response(alternative @ beta)
            effects[index] = (mu1 - mu0).mean()
            jacobian[index] = (first1 @ alternative - gradient0) / len(X)


def apply_discrete_changes(
    beta: np.ndarray,
    X: np.ndarray,
    effects: np.ndarray,
    J: np.ndarray,
    discrete_indices: list[int],
    inverse_link,
    inverse_link_derivative,
    atmeans: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    """Replace derivative effects with 0-to-1 changes for independent binary columns."""
    if not discrete_indices:
        return effects, J
    evaluation = X.mean(axis=0, keepdims=True) if atmeans else X
    effects, J = effects.copy(), J.copy()
    _discrete_changes(
        beta,
        evaluation,
        effects,
        J,
        [[i] for i in discrete_indices],
        {},
        lambda eta: (inverse_link(eta), inverse_link_derivative(eta)),
    )
    return effects, J


def _glm_margins(
    beta: np.ndarray,
    X: np.ndarray,
    family: str,
    names: list[str],
    factor_groups: dict[str, list[str]],
    discrete_vars: set[str],
    atmeans: bool,
    weights: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Compute marginal effects for the original variables of an expanded GLM."""
    positions = {name: i for i, name in enumerate(names)}
    products: dict[int, tuple[int, int]] = {}
    for name, index in positions.items():
        if "#" not in name:
            continue
        parts = [atom.removeprefix("c.") for atom in name.split("#")]
        if len(parts) != 2 or any(atom not in positions for atom in parts):
            raise NotImplementedError("GLM interaction margins require two-way terms with both main effects")
        products[index] = (positions[parts[0]], positions[parts[1]])

    groups = [[positions[v] for v in group if v in positions] for group in factor_groups.values()]
    discrete = {i for group in groups for i in group}
    for name in discrete_vars:
        if name in positions and positions[name] not in discrete:
            groups.append([positions[name]])
            discrete.add(positions[name])

    if atmeans:
        X = np.average(X, axis=0, weights=weights, keepdims=True)
        _set_products(X, products)
        weights = None

    def response(eta: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Use normalized weights summing to N for both effects and gradients."""
        mu, first, second = _glm_link(eta, family)
        if weights is not None:
            return mu * weights, first * weights, second * weights
        return mu, first, second

    _, first, second = response(X @ beta)
    effects, jacobian = _glm_derivatives(beta, X, first, second)
    if products:
        # The derivative of a product involves the other main effect.
        # Both beta and the linear predictor enter the delta-method gradient.
        continuous = {i for pair in products.values() for i in pair} - discrete
        for index in continuous:
            dx = np.zeros_like(X)
            dx[:, index] = 1.0
            for column, (left, right) in products.items():
                if left == index:
                    dx[:, column] += X[:, right]
                if right == index:
                    dx[:, column] += X[:, left]
            slope = dx @ beta
            effects[index] = first @ slope / len(X)
            jacobian[index] = (first @ dx + (second * slope) @ X) / len(X)

    _discrete_changes(
        beta,
        X,
        effects,
        jacobian,
        [group for group in groups if group],
        products,
        lambda eta: response(eta)[:2],
    )
    # Drop interaction rows only. All coefficients contribute to uncertainty.
    main = [i for i in range(len(names)) if i not in products]
    return effects[main], jacobian[main], [names[i] for i in main]


def _linear_margins(
    frame: pd.DataFrame,
    names: list[str],
    beta: np.ndarray,
    covariance: np.ndarray,
    df_resid: float | None,
    *,
    weights: np.ndarray | None = None,
    mode: str = "dydx",
) -> SimpleNamespace:
    """Compute linear effects on the original covariates, including interactions."""
    if mode not in ("dydx", "atmeans"):
        raise ValueError("margins type must be 'dydx' or 'atmeans'")
    if any("#" in name for name in names):
        design = np.column_stack(
            [np.ones(len(frame)) if name == "_cons" else frame[name].to_numpy(dtype=float) for name in names]
        )
        effects, jacobian, names = _glm_margins(
            beta,
            design,
            "linear",
            names,
            frame.attrs.get("stataflow_factor_groups", {}),
            set(frame.attrs.get("stataflow_discrete_columns", ())),
            mode == "atmeans",
            weights,
        )
    else:
        effects, jacobian = beta, np.eye(len(beta))
    return _build_margins_result(
        effects,
        jacobian,
        covariance,
        names,
        len(frame),
        df_resid=df_resid,
        data=frame,
    )


def _build_margins_result(
    effects: np.ndarray,
    J: np.ndarray,
    cov_beta: np.ndarray,
    coef_names: list[str],
    nobs: int,
    *,
    df_resid: float | None = None,
    data: pd.DataFrame | None = None,
    sample: list[bool] | None = None,
) -> SimpleNamespace:
    """Build margins result object with delta-method standard errors.

    Stata's margins, dydx(*) does not report marginal effects for the constant term.
    We drop _cons here if present.
    """
    effects = np.asarray(effects)
    J = np.asarray(J)
    cov_beta = np.asarray(cov_beta)

    names = list(coef_names)
    if "_cons" in names:
        cons_idx = names.index("_cons")
        names.pop(cons_idx)
        effects = np.delete(effects, cons_idx, axis=0)
        # The constant has no marginal effect to report, but uncertainty in
        # its estimate still contributes through the delta-method Jacobian.
        J = np.delete(J, cons_idx, axis=0)

    V_margins = J @ cov_beta @ J.T
    se = np.sqrt(np.maximum(np.diag(V_margins), 0.0))
    missing = unsupported_contrasts(data, sample) if data is not None else set()
    unavailable = [i for i, name in enumerate(names) if name in missing]
    if unavailable:
        effects = effects.astype(float, copy=True)
        effects[unavailable] = np.nan
        se[unavailable] = np.nan
    z = np.divide(effects, se, out=np.full_like(se, np.nan), where=se > 0)
    dist = norm_dist if df_resid is None else t_dist(df_resid)
    pvalues = 2 * dist.sf(np.abs(z))
    half_width = dist.ppf(0.975) * se
    ci_low = effects - half_width
    ci_high = effects + half_width

    return SimpleNamespace(
        nonestimable=tuple(names[i] for i in unavailable),
        params={name: float(effects[i]) for i, name in enumerate(names)},
        bse={name: float(se[i]) for i, name in enumerate(names)},
        tvalues={name: float(z[i]) for i, name in enumerate(names)},
        pvalues={name: float(pvalues[i]) for i, name in enumerate(names)},
        conf_int={name: (float(ci_low[i]), float(ci_high[i])) for i, name in enumerate(names)},
        nobs=nobs,
    )
