"""FAI_LinOP's own profile (D9, D21, SYS-023): read with ``tomllib``, rewritten with ``tomlkit``.

``tomlkit`` keeps comments, ordering and formatting when the staged flow saves answers into a hand-edited
profile. Only FAI_LinOP's settings live here; dotfiles stay in their native formats (D8).
The full schema and template arrive with M4 (``data/profile.template.toml``); M1 validates the shape the
core relies on: ``[modules]`` holds booleans, every other top-level key is a table.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any

import tomlkit
from tomlkit.items import Table
from tomlkit.toml_document import TOMLDocument

from fai_linop.core.errors import ProfileError

MODULES = "modules"


class Profile:
    def __init__(self, path: Path, text: str = "") -> None:
        self.path = path
        try:
            self.data: dict[str, Any] = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise ProfileError(f"{path}: invalid TOML: {exc}") from None
        self._doc: TOMLDocument = tomlkit.parse(text)
        self.dirty = False

    # --------------------------------------------------------------- load
    @classmethod
    def load(cls, path: Path) -> Profile:
        """Load ``path``; a missing file is an empty profile (created on the first save)."""
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        return cls(path, text)

    @property
    def exists(self) -> bool:
        return self.path.exists()

    # ------------------------------------------------------------- access
    def section(self, name: str) -> dict[str, Any]:
        value = self.data.get(name, {})
        return value if isinstance(value, dict) else {}

    def get(self, section: str, key: str, default: Any = None) -> Any:
        return self.section(section).get(key, default)

    def module_enabled(self, module_id: str, default: bool = False) -> bool:
        return bool(self.get(MODULES, module_id, default))

    def set(self, section: str, key: str, value: Any) -> None:
        """Set ``[section] key = value`` in both views; comments elsewhere stay untouched."""
        if self.get(section, key, _MISSING) == value:
            return
        table = self._doc.get(section)
        if table is None:
            table = tomlkit.table()
            self._doc.add(section, table)
        elif not isinstance(table, (Table, dict)):
            raise ProfileError(f"{self.path}: '{section}' is not a table")
        table[key] = value
        self.data.setdefault(section, {})[key] = value
        self.dirty = True

    def update(self, section: str, values: dict[str, Any]) -> None:
        for key, value in values.items():
            self.set(section, key, value)

    # --------------------------------------------------------------- save
    def dumps(self) -> str:
        return tomlkit.dumps(self._doc)

    def save(self, *, dry_run: bool = False) -> bool:
        """Write atomically when something changed; never in dry run. Returns True when written."""
        if dry_run or not self.dirty:
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{self.path.name}.tmp")
        tmp.write_text(self.dumps(), encoding="utf-8")
        if self.path.exists():
            os.chmod(tmp, self.path.stat().st_mode & 0o777)
        os.replace(tmp, self.path)
        self.dirty = False
        return True

    # ----------------------------------------------------------- validate
    def validate(self) -> list[str]:
        problems: list[str] = []
        for key, value in self.data.items():
            if not isinstance(value, dict):
                problems.append(f"top-level key '{key}' must be a table")
        for module_id, enabled in self.section(MODULES).items():
            if not isinstance(enabled, bool):
                problems.append(f"[modules] {module_id} must be true or false")
        return problems


_MISSING = object()
