"""Custom ``skill.md`` loader & multi-skill manager for SkyBlitz.

Allows importing, validating, enabling/disabling, and seamlessly switching
between multiple user-defined ``skill.md`` instruction sets stored under
``%LOCALAPPDATA%\\SkyBlitz\\skills`` (or ``~/.skyblitz/skills`` / a custom directory).
"""

from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_SKILL_BYTES = 128 * 1024
_SAFE_SLUG_RE = re.compile(r"[^a-z0-9_-]+")
_FRONTMATTER_RE = re.compile(r"\A---\s*\r?\n(.*?)\r?\n---\s*\r?\n?", re.DOTALL)


def default_skills_dir() -> Path:
    """Return the default SkyBlitz skills directory."""
    base = (os.environ.get("LOCALAPPDATA") or "").strip()
    if base:
        return Path(base) / "SkyBlitz" / "skills"
    return Path.home() / ".skyblitz" / "skills"


@dataclass(frozen=True)
class SkillRecord:
    slug: str
    name: str
    description: str
    path: Path
    enabled: bool
    body: str


def _slugify(value: str) -> str:
    clean = _SAFE_SLUG_RE.sub("-", (value or "").strip().lower()).strip("-_")
    return clean[:64] or "custom-skill"


def _parse_frontmatter(text: str, fallback_name: str) -> tuple[str, str, str]:
    """Parse lightweight YAML-like ``name`` / ``description`` header from a skill.md file."""
    m = _FRONTMATTER_RE.match(text)
    name = fallback_name
    description = ""
    body = text
    if m:
        meta = m.group(1)
        body = text[m.end() :]
        for line in meta.splitlines():
            if ":" not in line:
                continue
            key, val = line.split(":", 1)
            k = key.strip().lower()
            v = val.strip().strip("\"'")
            if k == "name" and v:
                name = v
            elif k == "description" and v:
                description = v
    return name, description, body.strip()


class SkillManager:
    """Thread-safe registry for importing and toggling custom ``skill.md`` files."""

    def __init__(self, skills_dir: Path | None = None) -> None:
        self._lock = threading.RLock()
        self.skills_dir = Path(skills_dir) if skills_dir is not None else default_skills_dir()
        self._state_file = self.skills_dir / "_state.json"

    def _ensure_dir(self) -> None:
        self.skills_dir.mkdir(parents=True, exist_ok=True)

    def _load_state(self) -> dict[str, bool]:
        if not self._state_file.is_file():
            return {}
        try:
            raw = json.loads(self._state_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {str(k): bool(v) for k, v in raw.items()}
        except Exception:
            pass
        return {}

    def _save_state(self, state: dict[str, bool]) -> None:
        self._ensure_dir()
        self._state_file.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")

    def import_skill(self, source_path: str | Path, *, enabled: bool = True) -> SkillRecord:
        """Import a local ``skill.md`` file into SkyBlitz's skills directory."""
        src = Path(source_path).expanduser()
        if not src.is_file():
            raise FileNotFoundError(f"Skill file not found: {src}")
        data = src.read_bytes()
        if len(data) > MAX_SKILL_BYTES:
            raise ValueError(f"Skill file exceeds {MAX_SKILL_BYTES // 1024} KB limit")
        text = data.decode("utf-8", errors="replace").strip()
        if not text:
            raise ValueError("Skill file is empty")

        fallback = src.parent.name if src.name.lower() == "skill.md" else src.stem
        name, description, body = _parse_frontmatter(text, fallback or "Custom Skill")
        slug = _slugify(name)

        with self._lock:
            self._ensure_dir()
            dest = self.skills_dir / f"{slug}.md"
            dest.write_text(text, encoding="utf-8")
            state = self._load_state()
            state[slug] = bool(enabled)
            self._save_state(state)

        return SkillRecord(
            slug=slug,
            name=name,
            description=description,
            path=dest,
            enabled=bool(enabled),
            body=body,
        )

    def list_skills(self) -> list[SkillRecord]:
        with self._lock:
            if not self.skills_dir.is_dir():
                return []
            state = self._load_state()
            records: list[SkillRecord] = []
            for p in sorted(self.skills_dir.glob("*.md")):
                try:
                    text = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                slug = p.stem
                name, description, body = _parse_frontmatter(text, slug)
                records.append(
                    SkillRecord(
                        slug=slug,
                        name=name,
                        description=description,
                        path=p,
                        enabled=state.get(slug, True),
                        body=body,
                    )
                )
            return records

    def set_enabled(self, slug: str, enabled: bool) -> bool:
        clean = _slugify(slug)
        with self._lock:
            dest = self.skills_dir / f"{clean}.md"
            if not dest.is_file():
                return False
            state = self._load_state()
            state[clean] = bool(enabled)
            self._save_state(state)
            return True

    def active_instructions(self, *, max_chars: int = 8000) -> str:
        """Return concatenated instructions from all enabled skills within budget."""
        parts: list[str] = []
        used = 0
        for rec in self.list_skills():
            if not rec.enabled or not rec.body:
                continue
            chunk = f"### Skill: {rec.name}\n{rec.body}\n"
            if used + len(chunk) > max_chars:
                remaining = max(0, max_chars - used)
                if remaining > 64:
                    parts.append(chunk[:remaining].rstrip() + "\n…")
                break
            parts.append(chunk)
            used += len(chunk)
        return "\n".join(parts).strip()

    def remove_skill(self, slug: str) -> bool:
        clean = _slugify(slug)
        with self._lock:
            dest = self.skills_dir / f"{clean}.md"
            if not dest.is_file():
                return False
            dest.unlink()
            state = self._load_state()
            state.pop(clean, None)
            self._save_state(state)
            return True


_MANAGER_LOCK = threading.Lock()
_MANAGER_SINGLETON: SkillManager | None = None


def get_skill_manager() -> SkillManager:
    global _MANAGER_SINGLETON
    with _MANAGER_LOCK:
        if _MANAGER_SINGLETON is None:
            _MANAGER_SINGLETON = SkillManager()
        return _MANAGER_SINGLETON


__all__ = [
    "MAX_SKILL_BYTES",
    "SkillManager",
    "SkillRecord",
    "default_skills_dir",
    "get_skill_manager",
]
