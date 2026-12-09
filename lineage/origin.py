from __future__ import annotations

from dataclasses import dataclass, field

from intake.catalog import Bundle
from intake.evidence import SourceRef
from intake.fields import sha256
from intake.manifest import Chunk
from lineage.export_chain import ExportChain
from lineage.findings import Finding
from lineage.graph import ChunkGraph


@dataclass(frozen=True, order=True)
class Credit:
    module: str
    path: str
    revision: str
    owner: str
    release: str

    def record(self):
        return {
            "module": self.module,
            "path": self.path,
            "revision": self.revision,
            "owner": self.owner,
            "release": self.release,
        }


@dataclass
class Attribution:
    chunk: str
    credits: set[Credit] = field(default_factory=set)
    problems: set[Finding] = field(default_factory=set)
    exports: list[dict] = field(default_factory=list)

    def record(self):
        return {
            "chunk": self.chunk,
            "credits": [item.record() for item in sorted(self.credits)],
            "findings": [item.record() for item in sorted(self.problems)],
            "exports": list(self.exports),
        }


class OriginReader:
    def __init__(self, bundle: Bundle, chain: ExportChain | None = None):
        self.bundle = bundle
        self.chain = chain if chain is not None else ExportChain(bundle)

    def resolve(self, module: str, ref: SourceRef, result: Attribution):
        source = self.bundle.evidence.sources.get(ref.path)
        subject = f"{module}/{ref.path}"
        if source is None:
            result.problems.add(Finding("unknown-source", subject, ref.revision))
            return
        if source.ref.revision != ref.revision:
            result.problems.add(Finding("source-revision", subject, ref.revision))
            return
        result.credits.add(Credit(
            module=module,
            path=source.ref.path,
            revision=source.ref.revision,
            owner=source.owner,
            release=source.release,
        ))

    def resolve_export(self, module: str, name: str, result: Attribution):
        """Follow a public export through every rename to its defining source."""

        resolution = self.chain.resolve(module, name)
        for finding in resolution.findings:
            result.problems.add(finding)
        terminal = resolution.terminal
        result.exports.append({
            "module": module,
            "name": name,
            "path": terminal.path if terminal is not None else None,
            "revision": terminal.revision if terminal is not None else None,
            "chain": [hop.record() for hop in resolution.chain],
        })
        if terminal is None:
            return
        # The terminal source is defined by the last module reached before the
        # source reference; it must be declared among that module's inputs.
        owner_module = resolution.hops[-1].module if resolution.hops else module
        owner = self.bundle.evidence.modules.get(owner_module)
        declared = {ref.path: ref for ref in owner.inputs} if owner is not None else {}
        declared_ref = declared.get(terminal.path)
        if declared_ref is None:
            result.problems.add(Finding(
                "reexport-source", owner_module, terminal.path,
            ))
            return
        if declared_ref.revision != terminal.revision:
            result.problems.add(Finding(
                "export-revision", f"{owner_module}/{terminal.path}",
                terminal.revision,
            ))
            return
        self.resolve(owner_module, terminal, result)

    def inspect(self, chunk: Chunk) -> Attribution:
        result = Attribution(chunk.key)
        payload = self.bundle.payloads.get(chunk.file)
        if payload is None:
            result.problems.add(Finding("missing-output", chunk.key, chunk.file))
        else:
            if len(payload) != chunk.size:
                result.problems.add(Finding("output-size", chunk.file, str(len(payload))))
            actual = sha256(payload)
            if actual != chunk.checksum:
                result.problems.add(Finding("output-digest", chunk.file, actual))
        for key in chunk.modules:
            module = self.bundle.evidence.modules.get(key)
            if module is None:
                result.problems.add(Finding("unknown-module", chunk.key, key))
                continue
            refs = set(module.inputs)
            if not refs and not any(
                export.is_reexport for export in module.exports.values()
            ):
                result.problems.add(Finding("no-inputs", key, chunk.key))
            for ref in module.inputs:
                self.resolve(key, ref, result)
            for name, export in sorted(module.exports.items()):
                if isinstance(export.target, SourceRef):
                    if export.target not in refs:
                        result.problems.add(Finding("unlisted-input", key, name))
                self.resolve_export(key, name, result)
        return result


@dataclass
class Trace:
    entry: str
    graph: list[dict]
    chunks: dict[str, Attribution]
    problems: set[Finding]

    def record(self) -> dict:
        owners = set()
        sources = set()
        for result in self.chunks.values():
            for credit in result.credits:
                owners.add(credit.owner)
                sources.add((credit.path, credit.revision))
        return {
            "entry": self.entry,
            "graph": self.graph,
            "chunks": [value.record() for value in self.chunks.values()],
            "findings": [item.record() for item in sorted(self.problems)],
            "owners": sorted(owners),
            "sourceCount": len(sources),
        }


def trace_entry(bundle: Bundle, key: str) -> Trace:
    manifest = bundle.manifest
    entry = manifest.entries[key]
    walk = ChunkGraph(manifest).walk(entry.chunk)
    chunks = {}
    problems = set()
    for origin, target in walk.missing:
        problems.add(Finding("missing-chunk", origin, target))
    reader = OriginReader(bundle)
    for chunk_key in walk.order:
        result = reader.inspect(manifest.chunks[chunk_key])
        chunks[chunk_key] = result
        problems.update(result.problems)
    root = manifest.chunks.get(entry.chunk)
    module = bundle.evidence.modules.get(entry.module)
    if root is None or entry.module not in root.modules or module is None:
        problems.add(Finding("entry-module", key, entry.module))
    else:
        for name in entry.surface:
            if name not in module.exports:
                problems.add(Finding("missing-export", entry.module, name))
            else:
                # Surface names must resolve through the export list to a
                # defined source, even after several public renames.
                resolution = reader.chain.resolve(entry.module, name)
                problems.update(resolution.findings)
                if resolution.terminal is None:
                    problems.add(Finding("unresolved-export", entry.module, name))
    return Trace(key, walk.describe(manifest), chunks, problems)
