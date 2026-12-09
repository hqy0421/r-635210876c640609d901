"""Resolve public export names through module re-export (rename) chains.

A module may republish another module's named export under its own public
name.  A chain can span several such renames, but every chain ends at the
source revision that actually defines the exported surface.  The resolver
walks those hops so prechecks validate the terminal definition rather than
only the entry's immediate module.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from intake.catalog import Bundle
from intake.evidence import ReExportRef, SourceRef
from lineage.findings import Finding


@dataclass(frozen=True)
class Hop:
    module: str
    name: str

    def record(self):
        return {"module": self.module, "name": self.name}


@dataclass
class Resolution:
    hops: list[Hop] = field(default_factory=list)
    terminal: SourceRef | None = None
    findings: list[Finding] = field(default_factory=list)

    @property
    def chain(self) -> tuple[Hop, ...]:
        return tuple(self.hops)

    def record(self):
        return {
            "chain": [hop.record() for hop in self.hops],
            "path": self.terminal.path if self.terminal is not None else None,
            "revision": self.terminal.revision if self.terminal is not None else None,
        }


class ExportChain:
    """Index of every public export and the chain reaching its terminal source."""

    def __init__(self, bundle: Bundle):
        self.bundle = bundle
        self.modules = bundle.evidence.modules
        self._cache: dict[tuple[str, str], Resolution] = {}

    def resolve(self, module: str, name: str) -> Resolution:
        cached = self._cache.get((module, name))
        if cached is not None:
            return cached
        result = Resolution()
        self._cache[(module, name)] = result
        self._walk(module, name, result, set())
        return result

    def _walk(self, module: str, name: str, result: Resolution, seen: set[tuple[str, str]]):
        identity = (module, name)
        if identity in seen:
            result.findings.append(Finding(
                "export-cycle", module,
                " -> ".join(f"{item[0]}/{item[1]}" for item in (*seen, identity)),
            ))
            return
        seen = seen | {identity}
        record = self.modules.get(module)
        if record is None:
            result.findings.append(Finding("reexport-module", module, name))
            return
        export = record.exports.get(name)
        if export is None:
            result.findings.append(Finding("reexport-export", module, name))
            return
        result.hops.append(Hop(module, name))
        target = export.target
        if isinstance(target, SourceRef):
            result.terminal = target
            return
        if isinstance(target, ReExportRef):
            self._walk(target.module, target.name, result, seen)
