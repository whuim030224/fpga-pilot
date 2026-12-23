"""Workspace sandbox enforcement to prevent path traversal outside project root."""

from __future__ import annotations

from pathlib import Path


class SandboxViolationError(PermissionError):
    """Raised when a path resolves outside the configured workspace sandbox."""


class WorkspaceSandbox:
    """Resolve and validate file paths relative to the configured workspace root."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def resolve(self, path: str | Path, *, must_exist: bool = False) -> Path:
        raw = Path(path)
        candidate = raw.resolve() if raw.is_absolute() else (self.root / raw).resolve()
        try:
            candidate.relative_to(self.root)
        except ValueError as exc:
            raise SandboxViolationError(
                f"Path '{path}' resolves to '{candidate}', outside workspace sandbox '{self.root}'."
            ) from exc

        if must_exist and not candidate.exists():
            raise FileNotFoundError(f"File not found inside workspace: {candidate}")
        return candidate

    def relpath(self, path: Path) -> str:
        resolved = path.resolve()
        try:
            return resolved.relative_to(self.root).as_posix()
        except ValueError:
            return resolved.as_posix()
