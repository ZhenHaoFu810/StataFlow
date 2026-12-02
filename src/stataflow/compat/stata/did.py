"""Stata DID command wrappers."""

from __future__ import annotations

from typing import Optional

import numpy as np

from stataflow.results.result import ResultSchema
from stataflow.compat.stata._options import reject_unsupported_options
from stataflow.estimators import DIDImputation, EventStudyInteract, CSDID


def did_imputation(
    data,
    y: str,
    id: str,
    time: str,
    first_treat: str,
    *,
    cluster: Optional[str] = None,
    allhorizons: bool = False,
    autosample: bool = False,
    window: Optional[list[int]] = None,
    minn: Optional[int] = 30,
    controls: Optional[list[str]] = None,
    unitcontrols: Optional[list[str]] = None,
    timecontrols: Optional[list[str]] = None,
    pretrends: int = 0,
    wtr: Optional[list[str]] = None,
    hetby: Optional[str] = None,
    saveestimates: Optional[str] = None,
    saveweights: bool = False,
    sum: bool = False,
    **kwargs,
) -> ResultSchema:
    """
    Stata-compatible wrapper for ``did_imputation``.

    Maps to :class:`stataflow.estimators.DIDImputation`.

    Parameters
    ----------
    first_treat : str
        Name of the variable recording the first treatment period for each
        unit. This wrapper follows Stata's native ``did_imputation`` encoding:
        missing values identify never-treated units (the control group), while
        every finite value, including zero or a negative period, identifies a
        treated cohort. No silent recoding is performed.
    cluster : str, optional
        Cluster variable for cluster-robust standard errors.
        Defaults to ``id`` (the unit identifier) when not provided,
        matching Stata's ``did_imputation`` default behavior.
    window : list[int], optional
        Not supported in the Stata-compatible wrapper for the current target
        Stata ado (Borusyak ``did_imputation`` Nov 2023), which rejects
        ``window()``. Use :meth:`DIDImputation.fit` directly for the
        Python-native horizon-filtering extension.
    minn : int, optional
        Minimum effective treated sample per effect (default 30). An explicit
        zero disables suppression of small effective samples.
    """
    reject_unsupported_options("did_imputation", kwargs)
    if window is not None:
        raise NotImplementedError(
            "window is not supported by the current target Stata did_imputation ado "
            "(Nov 2023). Use DIDImputation.fit(window=...) as a Python-native "
            "extension, or omit window for Stata-compatible runs."
        )

    model = DIDImputation(
        data=data,
        y=y,
        id=id,
        time=time,
        first_treat=first_treat,
    )
    return model.fit(
        cluster=cluster,
        allhorizons=allhorizons,
        autosample=autosample,
        window=window,
        minn=minn,
        controls=controls,
        unitcontrols=unitcontrols,
        timecontrols=timecontrols,
        pretrends=pretrends,
        wtr=wtr,
        hetby=hetby,
        saveestimates=saveestimates,
        saveweights=saveweights,
        sum=sum,
    )


def eventstudyinteract(
    data,
    y: str,
    *,
    cohort: str,
    control_cohort: str,
    absorb: list[str],
    event_dummies: Optional[list[str]] = None,
    time: Optional[str] = None,
    first_treat: Optional[str] = None,
    horizons: Optional[list[int]] = None,
    omit: Optional[int] = None,
    vce: str = "ols",
    cluster: Optional[str] = None,
    covariates: Optional[list[str]] = None,
    aweight: Optional[str] = None,
    **kwargs,
) -> ResultSchema:
    """
    Stata-compatible wrapper for ``eventstudyinteract``.

    Maps to :class:`stataflow.estimators.EventStudyInteract`.

    Parameters
    ----------
    event_dummies : list[str], optional
        Pre-generated relative-time dummy variable names. If provided,
        ``time``, ``first_treat``, and ``horizons`` are ignored.
    time, first_treat, horizons, omit
        Alternative auto-generation mode. The wrapper creates dummy
        variables ``Dm{h}`` (for ``h < 0``), ``D0``, or ``Dp{h}``
        (for ``h > 0``) on a copy of ``data``. Event times outside the
        requested horizon range are binned into the nearest endpoint;
        never-treated observations remain zero in every event dummy.
        The horizon ``omit`` is excluded as the reference category.
    """
    reject_unsupported_options("eventstudyinteract", kwargs)

    df = data.copy()

    if event_dummies is not None:
        used_event_dummies = list(event_dummies)
    else:
        if time is None or first_treat is None or horizons is None:
            raise ValueError(
                "Either event_dummies or (time, first_treat, horizons) must be provided."
            )
        if omit is not None and omit not in horizons:
            raise ValueError("omit must be one of the horizons.")

        used_event_dummies = []
        rel_time = df[time] - df[first_treat]
        rel_time = rel_time.where(df[first_treat] > 0, np.nan)
        rel_time = rel_time.clip(lower=min(horizons), upper=max(horizons))

        for h in horizons:
            if h == omit:
                continue
            if h < 0:
                col = f"Dm{abs(h)}"
            elif h == 0:
                col = "D0"
            else:
                col = f"Dp{h}"
            df[col] = (rel_time == h).astype(float)
            used_event_dummies.append(col)

    model = EventStudyInteract(
        data=df,
        y=y,
        event_dummies=used_event_dummies,
        cohort=cohort,
        control_cohort=control_cohort,
        absorb=absorb,
        covariates=covariates,
        weights=aweight,
    )
    return model.fit(vce=vce, cluster=cluster)


def csdid(
    data,
    y: str,
    id: str,
    time: str,
    first_treat: str,
    *,
    method: str = "reg",
    vce: Optional[str] = None,
    cluster: Optional[str] = None,
    xvars: Optional[list[str]] = None,
    notyet: bool = False,
    window: Optional[list[int]] = None,
    minn: Optional[int] = None,
    gtcontrol: Optional[bool] = None,
    longdiff: bool = False,
    long: bool = False,
    long2: bool = False,
    asinr: bool = False,
    pscoretrim: Optional[float] = None,
    saverif: Optional[str] = None,
    wboot: bool = False,
    rseed: Optional[int] = None,
    pointwise: bool = False,
    **kwargs,
) -> CSDID:
    """
    Stata-compatible wrapper for ``csdid``.

    Maps to :class:`stataflow.estimators.CSDID`.

    Returns the fitted :class:`CSDID` model object.  The default result
    contract (ADR-0005) is: ``model.result`` returns the default (event)
    aggregation as a :class:`ResultSchema`, and ``model.summary()`` /
    ``model.display()`` delegate to it.  Use ``model.estat()`` for explicit
    post-estimation aggregation (``event``, ``simple``, ``group``,
    ``calendar``, ``pretrend``); ``aggtype`` is an argument of
    :meth:`CSDID.estat`, not of this wrapper.
    """
    for option, value in (
        ("window", window),
        ("minn", minn),
        ("gtcontrol", gtcontrol),
        ("longdiff", longdiff),
        ("long", long),
        ("long2", long2),
        ("asinr", asinr),
        ("pscoretrim", pscoretrim),
        ("saverif", saverif),
        ("wboot", wboot),
        ("rseed", rseed),
        ("pointwise", pointwise),
    ):
        if value is not None and value is not False:
            raise NotImplementedError(
                f"{option} is a known Stata csdid option but is not implemented."
            )

    reject_unsupported_options("csdid", kwargs)

    model = CSDID(
        data=data,
        y=y,
        id=id,
        time=time,
        first_treat=first_treat,
        xvars=xvars,
    )
    model.fit(method=method, vce=vce, cluster=cluster, notyet=notyet)
    return model
