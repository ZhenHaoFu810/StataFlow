"""Stata factor-variable parser and expansion for compat.stata wrappers.

Supported syntax (Phase C subset):
- ``x1`` (bare variable, passed through)
- ``c.x1`` (continuous, passed through as ``x1``)
- ``i.g1`` (categorical indicator, base level omitted)
- ``ib2.g1`` / ``b2.g1`` (categorical indicator with explicit base level)
- ``o2.g1`` (categorical indicator with explicit omitted level)
- ``c.x1#c.x2`` (continuous × continuous interaction)
- ``c.x1##c.x2`` (continuous + continuous + interaction)
- ``i.g1#i.g2`` (categorical × categorical interaction)
- ``i.g1##i.g2`` (categorical main effects + interaction)
- ``i.g1#c.x1`` (categorical × continuous interaction)
- ``i.g1##c.x1`` (categorical main effects + continuous + interaction)
- ``c.x1#i.g1`` / ``c.x1##i.g1`` (mixed interaction, symmetric with ``i.g1#c.x1``)
- ``x1#x2`` / ``x1##x2`` (bare variables inside ``#`` / ``##`` are treated as continuous)
- ``x1#i.g`` / ``x1##i.g`` / ``i.g#x1`` / ``i.g##x1`` (mixed bare/continuous and categorical)
- ``i.g1#i.g2#c.x3`` / ``i.g1##i.g2##c.x3`` (three-way and higher-order interactions)

Explicitly rejected with ``ValueError``:
- ``ib.``, ``b.``, ``o.`` (without level number)
- time-series operators (``L.x``, ``F.x``, etc.)
- any other Stata factor syntax not listed above.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from itertools import product
from typing import NamedTuple

import numpy as np
import pandas as pd

from stataflow._factor_design import _Recipe, materialize
from stataflow.estimators._absorb_spec import AbsorbSpec
from stataflow.estimators._sample import numeric_weights, retained_positions
from stataflow.results.result import CoefficientRow, ResultSchema

# Regexes for unsupported syntax that must be hard-rejected
_UNSUPPORTED_PATTERNS = [
    (re.compile(r"\bib\."), "base indicators without level (ib.)"),
    (re.compile(r"\bb\."), "base levels without level (b.)"),
    (re.compile(r"\bo\."), "omitted levels without level (o.)"),
    (re.compile(r"\b[LFDFG12]\d*\."), "time-series operators (L., F., D., etc.)"),
]

# Regex for a simple factor atom: c.var or i.var or bare var
_ATOM_RE = re.compile(r"^(c|i)\.(.+)$")


def _reject_unsupported(term: str) -> None:
    """Raise ValueError if term contains unsupported factor syntax."""
    for pat, desc in _UNSUPPORTED_PATTERNS:
        if pat.search(term):
            raise ValueError(f"Unsupported factor syntax ({desc}) in term: {term}")


def _strip_factor_prefix(atom: str) -> str:
    """Return the variable name after stripping c., i., ib#., b#., o#., i(...). prefixes."""
    patterns = [
        r"^ib\d+\.",
        r"^b\d+\.",
        r"^o\d+\.",
        r"^i\([^)]+\)\.",
        r"^[ci]\.",
    ]
    for pat in patterns:
        m = re.match(pat, atom)
        if m:
            return atom[m.end() :]
    if "." in atom:
        raise ValueError(f"Invalid factor term atom: {atom}")
    return atom


def get_underlying_vars(term: str) -> list[str]:
    """Extract underlying DataFrame column names from a Stata factor expression.

    Examples
    --------
    - ``i.g`` -> ``['g']``
    - ``c.x`` -> ``['x']``
    - ``i.g##c.x`` -> ``['g', 'x']``
    - ``i.g#i.h`` -> ``['g', 'h']``
    - ``ib2.g`` -> ``['g']``
    - ``i(1 2).g`` -> ``['g']``
    - ``o2.g`` -> ``['g']``
    """
    _reject_unsupported(term)
    parts = re.split(r"(##|#)", term)
    parts = [p for p in parts if p and p not in ("#", "##")]
    seen: set[str] = set()
    out: list[str] = []
    for atom in parts:
        var = _strip_factor_prefix(atom)
        if var not in seen:
            seen.add(var)
            out.append(var)
    return out


class _Atom(NamedTuple):
    """A single variable and its categorical modifiers, before expansion."""

    name: str
    categorical: bool = False
    base: int | None = None
    omit: int | None = None


_Term = tuple[_Atom, ...]


def _parse_atom(text: str) -> _Atom:
    text = text.strip()
    match = re.fullmatch(r"(ib|b|o)([0-9]+)\.([^.]+)", text)
    if match:
        level = int(match[2])
        if match[1] == "o":
            return _Atom(match[3], True, omit=level)
        return _Atom(match[3], True, base=level)
    match = _ATOM_RE.fullmatch(text)
    if match:
        return _Atom(match[2], match[1] == "i")
    if not text or "." in text:
        raise ValueError(f"Invalid factor term atom: {text}")
    # The Python shorthand treats bare variables as continuous even inside #.
    return _Atom(text)


def _parse_terms(terms: list[str]) -> list[_Term]:
    """Expand ## in Stata order and canonicalize categorical factors first."""
    expanded: dict[_Term, None] = {}
    bases: dict[str, int] = {}
    for term in terms:
        _reject_unsupported(term)
        atoms = [_parse_atom(item) for item in re.split(r"##|#", term)]
        if len(atoms) > 1:
            # In interactions Stata expands o#.g as i.g, including the
            # lower-order terms that ## contributes.
            atoms = [atom._replace(omit=None) for atom in atoms]
        for atom in atoms:
            if atom.base is not None and bases.setdefault(atom.name, atom.base) != atom.base:
                raise ValueError(f"Factor {atom.name!r} has conflicting base levels (Stata r(198))")
        atoms.sort(key=lambda atom: not atom.categorical)
        if "##" in term:
            if "#" in term.replace("##", ""):
                raise ValueError("Mixed # and ## operators are not supported")
            # A##B##C expands to A, B, A#B, C, A#C, B#C, A#B#C.
            parts: list[_Term] = [()]
            for atom in atoms:
                parts += [subset + (atom,) for subset in parts]
            expanded.update(dict.fromkeys(parts[1:]))
        else:
            expanded[tuple(atoms)] = None
    return [tuple(a._replace(base=bases.get(a.name)) if a.categorical else a for a in term) for term in expanded]


def _indicator_levels(series: pd.Series, atom: _Atom) -> tuple[int, ...]:
    """Use observed numeric levels, independent of pandas category metadata."""
    if _is_string_like_variable(series):
        raise ValueError(
            f"string variables may not be used as factor variables (Stata r(109)); "
            f"variable '{series.name}' has dtype {series.dtype}"
        )
    seen = series.dropna().unique()
    if any(
        not isinstance(level, (int, float, np.integer, np.floating, np.bool_))
        or not np.isfinite(level)
        or level < 0
        or int(level) != level
        for level in seen
    ):
        raise ValueError(f"Factor variable {atom.name!r} must contain nonnegative integers (Stata r(452))")
    levels = tuple(sorted(int(level) for level in seen))
    for spec in (atom.base, atom.omit):
        if spec is not None and spec not in levels:
            raise ValueError(f"Specified level {spec} not found among available levels: {list(levels)}")
    return levels


def _is_string_like_variable(series: pd.Series) -> bool:
    if isinstance(series.dtype, pd.CategoricalDtype):
        return any(isinstance(v, str) for v in series.cat.categories)
    if series.dtype == object:
        return any(isinstance(v, str) for v in series.dropna().unique())
    return bool(pd.api.types.is_string_dtype(series.dtype))


def _term_rows(
    term: _Term,
    levels: dict[_Atom, tuple[int, ...]],
    lower_terms: list[frozenset[str]],
) -> Iterator[tuple[str, bool, bool, _Recipe]]:
    """Choose active cells with respect to the complete model specification.

    A categorical reference level is an estimable slope in i.g#c.x unless
    c.x is present separately. With two categorical factors only the joint
    reference cell is redundant until a main effect is added. Group terms
    by the same continuous product so unrelated slopes cannot cause drops.
    """
    factors = [atom for atom in term if atom.categorical]
    continuous = [atom for atom in term if not atom.categorical]
    bases = [atom.base if atom.base is not None else levels[atom][0] for atom in factors if levels[atom]]
    for cell in product(*(levels[atom] for atom in factors)):
        nonbase = frozenset(atom.name for atom, v, base in zip(factors, cell, bases, strict=True) if v != base)
        omitted = any(nonbase <= included for included in lower_terms)
        omitted |= any(v == atom.omit for atom, v in zip(factors, cell, strict=True))
        components = []
        for atom, v, base in zip(factors, cell, bases, strict=True):
            if len(levels[atom]) == 1:
                suffix = "o" if omitted else ""
            elif v == base:
                suffix = "b"
            else:
                suffix = "o" if omitted else ""
            components.append(f"{v}{suffix}.{atom.name}")
        for atom in continuous:
            prefix = ("co." if omitted else "c.") if len(term) > 1 else ""
            components.append(prefix + atom.name)
        recipe: _Recipe = tuple((atom.name, level) for atom, level in zip(factors, cell, strict=True))
        recipe += tuple((atom.name, None) for atom in continuous)
        yield "#".join(components), omitted, omitted and len(nonbase) < len(factors), recipe


def restore_factor_omitted_rows(result: ResultSchema, expanded_data: pd.DataFrame) -> ResultSchema:
    """Add Stata base/omitted coefficient rows and matching zero VCE rows."""
    layout = expanded_data.attrs.get("stataflow_factor_result_layout", [])
    if not layout:
        return result

    old_coefficients = result.coefficients
    old_names = [row.name for row in old_coefficients]
    old_positions = {name: i for i, name in enumerate(old_names)}
    consumed: set[str] = set()
    new_coefficients: list[CoefficientRow] = []
    source_positions: list[int | None] = []
    eform = result.model.family_metadata.get("eform", False)

    for spec in layout:
        active = spec.get("active")
        if active in old_positions:
            consumed.add(active)
            new_coefficients.append(old_coefficients[old_positions[active]])
            source_positions.append(old_positions[active])
        elif active is None or "#" in active:
            # An empty interaction cell can be omitted even when its main
            # levels are observed. Keep its slot in the coefficient table.
            name = spec["name"]
            if active is not None:
                name = re.sub(r"(^|#)([0-9]+)\.", r"\1\2o.", name)
                name = name.replace("#c.", "#co.")
            new_coefficients.append(
                CoefficientRow(
                    name=name,
                    beta=1.0 if eform else 0.0,
                    std_err=np.nan if eform else 0.0,
                    t_stat=np.nan if eform else 0.0,
                    p_value=np.nan if eform else 1.0,
                    ci_low=np.nan if eform else 0.0,
                    ci_high=np.nan if eform else 0.0,
                    is_base=bool(spec.get("is_base", False)),
                    is_omitted=True,
                )
            )
            source_positions.append(None)

    for i, row in enumerate(old_coefficients):
        if row.name not in consumed:
            new_coefficients.append(row)
            source_positions.append(i)

    if source_positions == list(range(len(old_names))):
        return result
    old_vce = np.asarray(result.variance.values, dtype=float)
    n_new = len(new_coefficients)
    new_vce = np.zeros((n_new, n_new), dtype=float)
    idx = [i for i, source in enumerate(source_positions) if source is not None]
    active = [source for source in source_positions if source is not None]
    if idx:
        new_vce[np.ix_(idx, idx)] = old_vce[np.ix_(active, active)]

    result.coefficients = new_coefficients
    result.variance.row_names = [row.name for row in new_coefficients]
    result.variance.values = new_vce.tolist()
    return result


def expand_factor_terms(
    data: pd.DataFrame,
    terms: list[str],
    screen_vars: list[str] | None = None,
    *,
    sample_weights: np.ndarray | None = None,
    absorb: list[str] | None = None,
    positive_outcome: str | None = None,
) -> tuple[pd.DataFrame, list[str]]:
    """Expand a list of Stata-style factor terms into concrete DataFrame columns.

    Parameters
    ----------
    data : pd.DataFrame
        Input data.
    terms : list[str]
        Terms such as ``["c.x1##c.x2", "i.g"]``.
    screen_vars : list[str], optional
        If provided, factor levels are determined only from rows where all
        *screen_vars* are non-missing. This aligns base/omitted levels with
        the actual estimation sample.
    sample_weights : ndarray, optional
        Select factor levels from positive-weight observations only.
    absorb : list[str], optional
        Exclude recursive singleton groups when selecting observed levels.
    positive_outcome : str, optional
        Exclude absorbed groups with zero total counts for PPML.

    Returns
    -------
    expanded_data : pd.DataFrame
        Copy of *data* with generated columns added.
    expanded_terms : list[str]
        Ordered list of concrete column names to use in estimation.
    """
    expanded = _parse_terms(terms)
    sources = set(data.attrs.get("stataflow_factor_sources", ()))
    categorical = {atom for term in expanded for atom in term if atom.categorical}
    input_names = {atom.name for term in expanded for atom in term}
    missing = input_names.difference(data.columns)
    if missing:
        raise ValueError(f"Variables not found in data: {sorted(missing)}")
    if not categorical and all(len(term) == 1 for term in expanded):
        # Keep the copy contract without attaching empty factor metadata.
        # Pandas deep-copies attrs on every subsequent column selection.
        return data.copy(), list(dict.fromkeys(term[0].name for term in expanded))
    if categorical:
        sources.update(atom.name for term in expanded if any(a.categorical for a in term) for atom in term)
    levels: dict[_Atom, tuple[int, ...]] = {}
    groups = dict(data.attrs.get("stataflow_factor_groups", {}))
    observed = dict(data.attrs.get("stataflow_observed_levels", {}))
    discrete = set(data.attrs.get("stataflow_discrete_columns", ()))
    base_levels = dict(data.attrs.get("stataflow_base_levels", {}))
    omissions: dict[str, set[int]] = {}
    for atom in categorical:
        if atom.omit is not None:
            omissions.setdefault(atom.name, set()).add(atom.omit)
    if categorical:
        present = sorted((sources | input_names | set(screen_vars or ())).intersection(data.columns))
        complete = data[present].notna().all(axis=1)
        if sample_weights is not None:
            complete &= numeric_weights(sample_weights, len(data)) > 0
        needed = {atom.name for atom in categorical}.union(absorb or ())
        if positive_outcome is not None:
            needed.add(positive_outcome)
        sample = data.loc[complete, sorted(needed)]
        if absorb:
            sample = sample.iloc[retained_positions(sample, absorb, positive_outcome=positive_outcome)]
        for atom in categorical:
            values = _indicator_levels(sample[atom.name], atom)
            levels[atom] = values
            observed[atom.name] = values
            base = atom.base if atom.base is not None else (values[0] if values else None)
            base_levels[atom.name] = base
            groups[atom.name] = [
                f"{v}.{atom.name}" for v in values if v != base and v not in omissions.get(atom.name, ())
            ]

    # A lower-order term supplies a reference direction only if it has
    # exactly the same continuous product. Look forward as well as backward.
    signatures = [
        (frozenset(a.name for a in term if a.categorical), tuple(sorted(a.name for a in term if not a.categorical)))
        for term in expanded
    ]
    layout = list(data.attrs.get("stataflow_factor_result_layout", []))
    recorded = {row["name"] for row in layout}
    recipes: dict[str, _Recipe] = {}
    active: dict[str, None] = {}
    for term, (factors, slopes) in zip(expanded, signatures, strict=True):
        lower = [other for other, product_names in signatures if product_names == slopes and other < factors]
        if not slopes:
            lower.append(frozenset())
        for name, omitted, base_row, recipe in _term_rows(term, levels, lower):
            if len(term) == 1 and factors and recipe[0][1] in omissions.get(term[0].name, ()):
                if not omitted:
                    name = f"{recipe[0][1]}o.{term[0].name}"
                omitted = True
            if not omitted:
                active[name] = None
                if len(term) > 1 or factors:
                    recipes[name] = recipe
                if len(term) == 1 and factors:
                    discrete.add(name)
            if name not in recorded:
                recorded.add(name)
                layout.append({"name": name, "active": None if omitted else name, "is_base": base_row})

    df = materialize(data, recipes)
    df.attrs.update(
        {
            "stataflow_discrete_columns": sorted(discrete),
            "stataflow_factor_sources": sorted(sources),
            "stataflow_observed_levels": observed,
            "stataflow_factor_groups": groups,
            "stataflow_base_levels": base_levels,
            "stataflow_factor_recipes": {**data.attrs.get("stataflow_factor_recipes", {}), **recipes},
            "stataflow_unsupported_factor_margins": bool(
                data.attrs.get("stataflow_unsupported_factor_margins")
                or any(len(term) > 2 or any(a.categorical for a in term) and len(term) > 1 for term in expanded)
            ),
            "stataflow_factor_result_layout": layout,
        }
    )
    return df, list(active)


def _parse_slope_term(term: str) -> AbsorbSpec:
    """Parse a single absorb term that may contain slope syntax.

    Supports:
    - ``firm_id`` → AbsorbSpec(var="firm_id", slopes=[], has_intercept=True)
    - ``firm_id##c.time`` → AbsorbSpec(var="firm_id", slopes=["time"], has_intercept=True)
    - ``firm_id#c.time`` → AbsorbSpec(var="firm_id", slopes=["time"], has_intercept=False)
    - ``firm_id##c.(x1 x2)`` → AbsorbSpec(var="firm_id", slopes=["x1", "x2"], has_intercept=True)
    """
    term = term.strip()

    if term and not any(char in term for char in "#()"):
        return AbsorbSpec(var=term, slopes=[])

    match = re.fullmatch(r"([^#()\s]+)(##?)c\.(?:\(([^#(),]*)\)|([^#(),\s]+))", term)
    if match:
        var, operator, grouped, single = match.groups()
        slopes = grouped.split() if grouped is not None else [single]
        if slopes:
            return AbsorbSpec(var=var, slopes=slopes, has_intercept=operator == "##")
    raise ValueError(f"Invalid absorb term {term!r}. Expected a group, group#c.x or group##c.(x y).")


def _split_absorb_string(value: str) -> list[str]:
    """Split an absorb string on whitespace, but not inside parentheses.

    This ensures ``firm_id##c.(x1 x2)`` stays as a single term.
    """
    terms = []
    current = []
    depth = 0
    for char in value:
        if char == "(":
            depth += 1
            current.append(char)
        elif char == ")":
            depth -= 1
            current.append(char)
        elif char.isspace() and depth == 0:
            if current:
                terms.append("".join(current))
                current = []
        else:
            current.append(char)
    if current:
        terms.append("".join(current))
    return terms


def parse_absorb(value: str | list | tuple) -> list[AbsorbSpec]:
    """Parse ``absorb`` argument allowing string, list, or tuple.

    Supports:
    - Space-separated string: ``"firm year"``
    - List of strings: ``["firm", "year"]``
    - List/tuple with slope syntax: ``[("firm_id", "time_trend")]``
    - List/tuple with multiple slopes: ``[("firm_id", ["x1", "x2"])]``
    - List/tuple with intercept flag: ``[("firm_id", "time_trend", False)]``
    - AbsorbSpec objects in a list or tuple (passed through as-is)

    Explicit slopes must be a nonempty name or sequence of names. The optional
    third field must be a boolean. Omit it to include the group intercept.

    Examples
    --------
    ``parse_absorb("firm year")`` → ``[AbsorbSpec("firm", []), AbsorbSpec("year", [])]``
    ``parse_absorb("firm_id##c.time")`` → ``[AbsorbSpec("firm_id", ["time"])]``
    ``parse_absorb([("firm_id", "time_trend")])`` → ``[AbsorbSpec("firm_id", ["time_trend"])]``
    """
    raw_terms: list | tuple
    if isinstance(value, str):
        raw_terms = _split_absorb_string(value)
    elif isinstance(value, (list, tuple)):
        raw_terms = value
    else:
        raise ValueError("absorb must be a string, list or tuple")
    if not raw_terms:
        raise ValueError("absorb must include at least one fixed effect")

    result: list[AbsorbSpec] = []
    for item in raw_terms:
        if isinstance(item, str):
            result.append(_parse_slope_term(item))
            continue
        if isinstance(item, AbsorbSpec):
            var, slopes, intercept = item.var, item.slopes, item.has_intercept
        elif isinstance(item, (list, tuple)) and 1 <= len(item) <= 3:
            var = item[0]
            slopes = item[1] if len(item) >= 2 else []
            if isinstance(slopes, str):
                slopes = [slopes]
            if len(item) >= 2 and isinstance(slopes, (list, tuple)) and not slopes:
                raise ValueError("An explicit absorb slope list cannot be empty")
            intercept = item[2] if len(item) == 3 else True
        else:
            raise ValueError("Expected an absorb term or (group, slopes, optional boolean intercept)")
        if not isinstance(var, str) or not var.strip():
            raise ValueError("The absorb group name must be a nonempty string")
        if not isinstance(intercept, (bool, np.bool_)):
            raise ValueError("The absorb intercept flag must be a boolean")
        if not isinstance(slopes, (list, tuple)) or any(not isinstance(s, str) or not s.strip() for s in slopes):
            raise ValueError("Each absorb slope name must be a nonempty string")
        if not slopes and not intercept:
            raise ValueError("An absorb term requires an intercept or at least one slope")
        if isinstance(item, AbsorbSpec):
            result.append(item)
        else:
            result.append(AbsorbSpec(var.strip(), list(slopes), bool(intercept)))
    return result
