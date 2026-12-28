"""Rebuild a fitted factor design without refitting or reselecting levels."""

from __future__ import annotations

from typing import Any

import pandas as pd

_Recipe = tuple[tuple[str, Any], ...]


def materialize(data: pd.DataFrame, recipes: dict[str, _Recipe]) -> pd.DataFrame:
    """Generate all requested columns in one concatenation, preserving missing rows."""
    if not recipes:
        return data.copy()
    pieces: dict[tuple[str, Any], pd.Series] = {}
    columns: dict[str, pd.Series] = {}
    for name, recipe in recipes.items():
        value = None
        for source, level in recipe:
            key = (source, level)
            if key not in pieces:
                raw = data[source]
                if level is None:
                    pieces[key] = raw.astype(float)
                else:
                    pieces[key] = raw.eq(level).astype(float).mask(raw.isna())
            value = pieces[key] if value is None else value * pieces[key]
        columns[name] = value
    frame = pd.concat(
        [data.drop(columns=list(recipes), errors="ignore"), pd.DataFrame(columns, index=data.index)], axis=1
    )
    frame.attrs = data.attrs.copy()
    return frame


def unsupported_contrasts(
    data: pd.DataFrame,
    sample: list[bool] | None = None,
) -> set[str]:
    """Flag discrete contrasts that would require an unobserved interaction cell.

    Compare both the requested group and its reference against every observed
    partner level. A continuous partner needs within-group variation to
    identify its slope. Independent contrasts remain available.
    """
    pairs: set[tuple[str, str, bool]] = set()
    for recipe in data.attrs.get("stataflow_factor_recipes", {}).values():
        if len(recipe) != 2:
            continue
        for (factor, level), (other, value) in (recipe, recipe[::-1]):
            if level is not None:
                pairs.add((factor, other, value is not None))
    if not pairs:
        return set()
    frame = data if sample is None else data.iloc[sample]
    bases = data.attrs["stataflow_base_levels"]
    invalid = set()
    for factor, other, categorical in pairs:
        if factor not in frame or other not in frame:
            raise NotImplementedError("Interaction margins require the original variable columns")
        counts = frame.groupby(factor, observed=True)[other].nunique()
        needed = frame[other].nunique() if categorical else 2
        base_missing = counts.get(bases[factor], 0) < needed
        for level, size in counts.items():
            if base_missing or size < needed:
                invalid.add(f"{int(level)}.{factor}")
    return invalid


def prediction_frame(training: pd.DataFrame, newdata: pd.DataFrame) -> pd.DataFrame:
    """Apply fitted contrasts to new data, without reselecting base levels."""
    recipes = training.attrs.get("stataflow_factor_recipes", {})
    for variable, observed in training.attrs.get("stataflow_observed_levels", {}).items():
        if variable in newdata and not newdata[variable].dropna().isin(observed).all():
            raise ValueError(f"Factor {variable!r} contains unseen levels. Observed levels were {observed}.")
    if not recipes:
        return newdata
    rebuild = {}
    for name, recipe in recipes.items():
        sources = {source for source, _ in recipe}
        missing = sources.difference(newdata.columns)
        if not missing:
            rebuild[name] = recipe
        elif name not in newdata:
            raise ValueError(f"Missing variables for prediction of {name!r}: {sorted(missing)}")
    return materialize(newdata, rebuild)
