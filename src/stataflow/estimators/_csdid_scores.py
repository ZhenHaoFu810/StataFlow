"""Two-period panel scores used by CSDID, following drdid 1.91."""

from __future__ import annotations

import numpy as np
from scipy.linalg import qr
from scipy.special import expit


def _check_design(covariates: np.ndarray, stage: str, weights: np.ndarray | None = None) -> None:
    """Reject a first stage that would require omitting a requested column."""
    error = f"rank-deficient {stage}; check covariates and overlap"
    if len(covariates) <= covariates.shape[1]:
        raise ValueError(error)
    # Partial out the intercept before pivoting. The comparison scale is the
    # original column sum of squares. Analytic weights are normalized to mean 1.
    centered = covariates - np.average(covariates, axis=0, weights=weights)
    if weights is not None:
        root = np.sqrt(weights / weights.mean())[:, None]
        covariates = covariates * root
        centered *= root
    total = np.sum(covariates**2, axis=0)
    if centered.shape[1] == 1:
        residual_ss = np.sum(centered**2, axis=0)
    else:
        r, pivots = qr(centered, mode="r", pivoting=True)
        residual_ss = np.diag(r) ** 2
        total = total[pivots]
    # Empirical Stata 17 rank transitions, probed at different column scales
    # and offsets in test_csdid_control_rank. Do not silently omit regressors.
    if np.any(residual_ss <= np.maximum(1e-9 * total, 1e-19)):
        raise ValueError(error)


def _propensity(x: np.ndarray, treated: np.ndarray, *, tilt: bool) -> np.ndarray:
    """Solve the logit likelihood or inverse probability tilting score by Newton steps."""
    d = treated.astype(float)
    control = ~treated
    beta = np.zeros(x.shape[1])
    intercept = np.log(d.sum() / control.sum())
    if tilt:
        # mlexp starts at zero and tries a half-unit intercept, then rescales
        # it by powers of two while the intercept-only objective improves.
        trial = np.copysign(0.5, intercept)
        while abs(trial) <= 2 * abs(intercept):
            if control.sum() * (np.exp(trial) - np.exp(beta[0])) >= d.sum() * (trial - beta[0]):
                break
            beta[0] = trial
            trial *= 2
    else:
        beta[0] = intercept

    def loss(index: np.ndarray) -> float:
        if tilt:
            with np.errstate(over="ignore"):
                return float(np.exp(index[control]).sum() - index[treated].sum())
        return float(np.logaddexp(0, index).sum() - index[treated].sum())

    previous = None
    for _ in range(100):
        index = x @ beta
        if tilt:
            # The tilt matches weighted control moments to the treated totals.
            fitted = np.zeros(len(d))
            fitted[control] = np.exp(index[control])
            curvature = fitted
        else:
            fitted = expit(index)
            curvature = fitted * (1 - fitted)
        info = (x.T * curvature) @ x
        gradient = x.T @ (d - fitted)
        try:
            step = np.linalg.solve(info, gradient)
        except np.linalg.LinAlgError as exc:
            raise ValueError("singular propensity model; check covariates and overlap") from exc

        current = loss(index)
        # Follow Stata's likelihood stopping rule. Also require a small step:
        # under separation the loss flattens while coefficients keep diverging.
        if (
            previous is not None
            and abs(previous - current) <= 1e-7 * (1 + abs(previous))
            and gradient @ step < 1e-5
            and np.max(np.abs(step)) < 1e-5
        ):
            return np.asarray(expit(index))
        previous = current
        rounding = 1e-14 * (1 + abs(current))
        for _ in range(30):
            candidate = beta + step
            value = loss(x @ candidate)
            if value <= current + rounding:
                break
            step *= 0.5
        else:
            break
        # Stata's Newton search tries an extra eighth of the accepted step
        # and doubles this increment while the objective keeps improving.
        stride = step / 8
        for _ in range(30):
            forward = loss(x @ (candidate + stride))
            if forward >= value - rounding:
                break
            candidate += stride
            value = forward
            stride *= 2
        beta = candidate
    raise ValueError("propensity model failed to converge; check separation and overlap")


def panel_score(
    change: np.ndarray, covariates: np.ndarray, treated: np.ndarray, method: str
) -> tuple[float, np.ndarray]:
    """Return ATT and centered influence contributions scaled by the pair sample size.

    Each row represents the same unit in both periods. Covariates are measured
    in the earlier period and the outcome regression uses controls only.
    """
    control = ~treated
    nt = treated.sum()
    if covariates.shape[1] == 0:
        # Regression adjustment with just an intercept is ordinary paired DID.
        avg_t = change[treated].mean()
        avg_c = change[control].mean()
        score = np.where(treated, (change - avg_t) / nt, -(change - avg_c) / control.sum())
        return float(avg_t - avg_c), score

    center = covariates.mean(axis=0)
    scale = covariates.std(axis=0)
    if np.any(scale == 0):
        raise ValueError("constant covariate in the paired sample")
    if method != "drimp":
        _check_design(covariates[control], "control outcome regression")
    scaled = (covariates - center) / scale
    if method != "reg":
        _check_design(covariates, "propensity model")
        if scaled.shape[1] > 1:
            # An orthogonal basis preserves the fitted index without squaring
            # the condition number of nearly parallel propensity regressors.
            scaled = np.linalg.qr(scaled, mode="reduced")[0] * np.sqrt(len(change))
    x = np.column_stack((np.ones(len(change)), scaled))
    xc = x[control]
    weights = np.ones(len(xc))
    if method != "reg":
        probability = _propensity(x, treated, tilt=method == "drimp")
        # csdid 1.81 passes pscoretrim(1); drdid caps probabilities before forming odds.
        p = np.minimum(probability, 1 - 1e-6)
        odds = p[control] / (1 - p[control])
        if not np.isfinite(odds.sum()) or odds.sum() <= 0:
            raise ValueError("invalid propensity weights; check overlap")
        if method == "drimp":
            weights = odds
            _check_design(covariates[control], "weighted control outcome regression", weights)

    root = np.sqrt(weights)
    beta, _, rank, _ = np.linalg.lstsq(xc * root[:, None], change[control] * root, rcond=None)
    if rank != x.shape[1]:
        raise ValueError("rank-deficient control outcome regression; check covariates and overlap")
    residual = change - x @ beta
    if method == "drimp":
        # IPT and weighted regression balance the first-stage moments.
        score = residual / nt
        score[control] *= -odds
        att = float(score.sum())
        score[treated] -= att / nt
        return att, score

    avg_t = float(residual[treated].mean())
    score = treated * (residual - avg_t) / nt
    imbalance = x[treated].mean(axis=0)
    att = avg_t
    if method == "dripw":
        # The normalized control mean also depends on the estimated logit.
        wc = odds / odds.sum()
        avg_c = float(wc @ residual[control])
        att -= avg_c
        control_score = wc * (residual[control] - avg_c)
        score[control] -= control_score
        imbalance -= wc @ xc
        info = (x.T * (probability * (1 - probability))) @ x
        logit_adjustment = np.linalg.solve(info, control_score @ xc)
        score -= (treated - p) * (x @ logit_adjustment)

    # Account for fitting the outcome regression in both reg and dripw.
    score[control] -= residual[control] * np.linalg.lstsq(xc.T, imbalance, rcond=None)[0]
    # drdid reports the mean of the recentered scores. The estimated logit
    # score need not sum to exactly zero at the last Newton iterate.
    att += float(score.sum())
    score -= score.mean()
    return att, score
