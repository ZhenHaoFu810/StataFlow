"""Cancellation-safe Poisson likelihood and deviance for GLM and PPML fits."""

from __future__ import annotations

import numpy as np
from scipy.special import gammaln, kl_div, xlogy


def half_deviance(y: np.ndarray, mu: float | np.ndarray) -> np.ndarray:
    """Return y * log(y / mu) - (y - mu) per observation, including y=0."""
    fitted = np.broadcast_to(mu, y.shape)
    terms = np.asarray(kl_div(y, fitted))
    delta = y - fitted
    close = (fitted > 0) & (np.abs(delta) <= fitted * 0.125)
    if close.any():
        # For v = (y - mu)/(y + mu), log(y/mu) = 2 * atanh(v).
        # Combine the leading linear terms first. Here |v| <= 1/15,
        # so the omitted v**15 term is below double precision relative to D.
        obs = y[close]
        diff = delta[close]
        v = (0.5 * diff) / (0.5 * obs + 0.5 * fitted[close])
        v2 = v * v
        series = np.full_like(v, 1 / 13)
        for power in (11, 9, 7, 5, 3):
            series = 1 / power + v2 * series
        terms[close] = diff * v + obs * (2 * v * v2 * series)
    return terms


def saturated_loglik(y: np.ndarray) -> np.ndarray:
    """Return the log likelihood at mu=y for nonnegative, possibly fractional counts."""
    result = np.empty_like(y, dtype=float)
    small = y < 16
    lower = y[small]
    result[small] = xlogy(lower, lower) - lower - gammaln(lower + 1)
    if not small.all():
        # Subtract log Gamma(y+1) analytically using Stirling's expansion.
        # At y >= 16 the first omitted term, 1/(156*y**13), is below 2e-18.
        upper = y[~small]
        inv = 1 / upper
        square = inv * inv
        correction = np.full_like(inv, -691 / 360360)
        for coefficient in (1 / 1188, -1 / 1680, 1 / 1260, -1 / 360, 1 / 12):
            correction = coefficient + square * correction
        result[~small] = -0.5 * (np.log(2 * np.pi) + np.log(upper)) - inv * correction
    return result


def poisson_fit_statistics(
    y: np.ndarray, mu: np.ndarray, weights: np.ndarray | None, *, null_model: bool = True
) -> tuple[float, float, float | None, float | None]:
    """Return log likelihood, deviance, twice the log-likelihood gain and pseudo R²."""

    def total(values: np.ndarray) -> float:
        return float(values.sum() if weights is None else weights @ values)

    loss = total(half_deviance(y, mu))
    saturated = total(saturated_loglik(y))
    ll = saturated - loss
    if not null_model:
        return ll, 2 * loss, None, None
    null_loss = total(half_deviance(y, float(np.average(y, weights=weights))))
    # The same saturated likelihood appears in both models and cancels.
    gain = null_loss - loss
    ll_null = saturated - null_loss
    return ll, 2 * loss, 2 * gain, -gain / ll_null if ll_null else None
