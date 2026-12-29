"""Fast, streaming directory analyzer & bug-report generator for SkyBlitz.

Designed to safely inspect folders and large source files (including 20k-1M+
line files via line-by-line streaming without loading whole files into RAM),
classify languages, catch Python syntax errors, and emit concise Markdown reports.
"""

from __future__ import annotations

import ast
import os
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "__pycache__",
        "node_modules",
        ".venv",
        "venv",
        "dist",
        "build",
        ".pytest_cache",
        "target",
    }
)

EXT_LANG: dict[str, str] = {
    ".py": "Python",
    ".pyw": "Python",
    ".lua": "Lua",
    ".c": "C",
    ".h": "C/C++ Header",
    ".cpp": "C++",
    ".cc": "C++",
    ".hpp": "C++ Header",
    ".rs": "Rust",
    ".swift": "Swift",
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".jsx": "JavaScript",
    ".json": "JSON",
    ".toml": "TOML",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".md": "Markdown",
    ".html": "HTML",
    ".css": "CSS",
    ".ps1": "PowerShell",
    ".bat": "Batch",
    ".sh": "Shell",
}

MAX_AST_BYTES = 2 * 1024 * 1024  # 2 MB cap for Python AST syntax checks


@dataclass
class FolderAnalysisReport:
    root: Path
    total_files: int = 0
    total_lines: int = 0
    total_bytes: int = 0
    languages: dict[str, int] = field(default_factory=dict)
    large_files: list[tuple[str, int]] = field(default_factory=list)
    syntax_errors: list[tuple[str, int, str]] = field(default_factory=list)
    truncated: bool = False

    def to_markdown(self) -> str:
        lines = [
            f"# Folder Analysis: `{self.root.name or self.root}`",
            "",
            f"- **Path:** `{self.root}`",
            f"- **Files scanned:** `{self.total_files:,}`" + (" *(limit reached)*" if self.truncated else ""),
            f"- **Total lines (streamed):** `{self.total_lines:,}`",
            f"- **Total size:** `{self.total_bytes / (1024 * 1024):.2f} MB`",
            "",
            "## Languages",
        ]
        if self.languages:
            for lang, count in sorted(self.languages.items(), key=lambda kv: (-kv[1], kv[0])):
                lines.append(f"- **{lang}:** {count:,} file(s)")
        else:
            lines.append("- *(No recognized source files found)*")

        lines.append("")
        lines.append("## Large Files (≥ 20,000 lines)")
        if self.large_files:
            for rel, nlines in self.large_files[:20]:
                lines.append(f"- `{rel}` — **{nlines:,}** lines")
        else:
            lines.append("- None detected.")

        lines.append("")
        lines.append("## Python Syntax Issues")
        if self.syntax_errors:
            for rel, lineno, msg in self.syntax_errors[:30]:
                lines.append(f"- `{rel}:{lineno}` — {msg}")
        else:
            lines.append("- No Python syntax errors found.")

        return "\n".join(lines) + "\n"


def count_lines_streaming(path: Path, *, chunk_bytes: int = 1024 * 1024) -> int:
    """Count newline-separated lines with constant memory (handles 1M+ line files)."""
    count = 0
    ends_with_nl = True
    try:
        with path.open("rb") as fh:
            while True:
                buf = fh.read(chunk_bytes)
                if not buf:
                    break
                count += buf.count(b"\n")
                ends_with_nl = buf.endswith(b"\n")
        if count == 0 and path.stat().st_size > 0:
            return 1
        if not ends_with_nl:
            count += 1
    except OSError:
        return 0
    return count


def analyze_folder(
    root: str | Path,
    *,
    max_files: int = 5000,
    large_line_threshold: int = 20_000,
) -> FolderAnalysisReport:
    """Walk ``root`` safely and return a structured analysis report."""
    base = Path(root).expanduser().resolve()
    if not base.is_dir():
        raise NotADirectoryError(f"Not a directory: {base}")

    report = FolderAnalysisReport(root=base)
    lang_counter: Counter[str] = Counter()

    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fname in sorted(filenames):
            if report.total_files >= max_files:
                report.truncated = True
                break
            fpath = Path(dirpath) / fname
            try:
                size = fpath.stat().st_size
            except OSError:
                continue
            report.total_files += 1
            report.total_bytes += size

            ext = fpath.suffix.lower()
            lang = EXT_LANG.get(ext)
            if lang:
                lang_counter[lang] += 1
                nlines = count_lines_streaming(fpath)
                report.total_lines += nlines
                rel = str(fpath.relative_to(base)).replace("\\", "/")
                if nlines >= large_line_threshold:
                    report.large_files.append((rel, nlines))
                if ext in {".py", ".pyw"} and size <= MAX_AST_BYTES:
                    try:
                        src = fpath.read_text(encoding="utf-8", errors="replace")
                        ast.parse(src, filename=rel)
                    except SyntaxError as exc:
                        report.syntax_errors.append((rel, int(exc.lineno or 0), exc.msg))
        if report.truncated:
            break

    report.languages = dict(lang_counter)
    report.large_files.sort(key=lambda item: -item[1])
    return report


__all__ = [
    "EXT_LANG",
    "FolderAnalysisReport",
    "SKIP_DIRS",
    "analyze_folder",
    "count_lines_streaming",
]
