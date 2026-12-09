from __future__ import annotations

from dataclasses import dataclass

from intake.fields import (
    DocumentError, digest, identifier, items, logical_path, mapping, schema,
    symbol, unique,
)


@dataclass(frozen=True)
class SourceRef:
    path: str
    revision: str

    @classmethod
    def read(cls, value, location):
        row = mapping(value, location)
        return cls(
            logical_path(row.get("path"), location),
            digest(row.get("rev"), location),
        )


@dataclass(frozen=True)
class ReExportRef:
    """A public name that is republished from another module's named export."""

    module: str
    name: str

    @classmethod
    def read(cls, value, location):
        row = mapping(value, location)
        return cls(
            identifier(row.get("module"), location),
            symbol(row.get("name"), location),
        )


def read_export_ref(value, location):
    """Resolve an export target: either a direct source or a re-exported name."""

    row = mapping(value, location)
    kind = row.get("kind", "source")
    if kind == "source":
        return SourceRef.read(row, location)
    if kind == "re-export":
        return ReExportRef.read(row, location)
    raise DocumentError(location, f"unknown export kind {kind!r}")


@dataclass(frozen=True)
class InputFile:
    ref: SourceRef
    owner: str
    release: str

    @classmethod
    def read(cls, value, location):
        row = mapping(value, location)
        return cls(
            ref=SourceRef.read(row, location),
            owner=identifier(row.get("owner"), location),
            release=identifier(row.get("release"), location),
        )


@dataclass(frozen=True)
class Export:
    name: str
    target: SourceRef | ReExportRef

    @classmethod
    def read(cls, value, location):
        row = mapping(value, location)
        return cls(
            name=symbol(row.get("name"), location),
            target=read_export_ref(row.get("target"), location),
        )

    @property
    def is_reexport(self) -> bool:
        return isinstance(self.target, ReExportRef)


@dataclass(frozen=True)
class Module:
    key: str
    inputs: tuple[SourceRef, ...]
    exports: dict[str, Export]

    @classmethod
    def read(cls, value, location):
        row = mapping(value, location)
        inputs = items(row, "inputs", location, SourceRef.read)
        unique(inputs, lambda ref: (ref.path, ref.revision), location)
        exports = items(row, "exports", location, Export.read)
        return cls(
            key=identifier(row.get("id"), location),
            inputs=inputs,
            exports=unique(exports, lambda item: item.name, location),
        )


@dataclass(frozen=True)
class Evidence:
    modules: dict[str, Module]
    sources: dict[str, InputFile]

    @classmethod
    def read(cls, build, exports, sources):
        for kind, row in (("exports", exports), ("sources", sources)):
            schema(row, kind)
            if row.get("build") != build:
                raise DocumentError(kind, "document belongs to a different build")
        modules = items(exports, "modules", "exports", Module.read)
        inputs = items(sources, "files", "sources", InputFile.read)
        return cls(
            modules=unique(modules, lambda module: module.key, "modules"),
            sources=unique(inputs, lambda source: source.ref.path, "sources"),
        )
