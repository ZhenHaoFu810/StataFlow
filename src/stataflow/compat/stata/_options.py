"""Parsing shared by the Stata-compatible command wrappers."""

from __future__ import annotations

from typing import TypeVar

_Cluster = TypeVar("_Cluster", bound=str | list[str] | None)


def reject_unsupported_options(
    command: str,
    options: dict[str, object],
    known: tuple[str, ...] = (),
) -> None:
    """Reject unimplemented Stata options and identify misspellings at the call site."""
    for name in known:
        if name in options:
            raise NotImplementedError(f"'{name}' is not yet supported by the {command} wrapper.")
    if options:
        raise ValueError(f"Unsupported arguments for {command}: {', '.join(sorted(options))}")


def parse_cluster_vce(
    command: str,
    vce: str,
    cluster: _Cluster,
) -> tuple[str, str | _Cluster]:
    """Resolve an inline cluster declaration before the wrapper screens the sample."""
    if vce is None or not vce.startswith("cluster "):
        return vce, cluster

    inline = vce.removeprefix("cluster ")
    if cluster is not None and cluster != inline and cluster != [inline]:
        # ivreghdfe also accepts space-separated names for two-way clustering.
        if command != "ivreghdfe" or cluster != inline.split():
            raise ValueError(
                f"{command}: conflicting cluster variables in vce={vce!r} and cluster={cluster!r}. "
                "Use vce='cluster' with the desired cluster variable(s)."
            )
    return "cluster", inline
