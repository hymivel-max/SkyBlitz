//! High-speed, constant-memory streaming directory & multi-language analyzer.
//!
//! Scans project trees in native Rust, counting lines via buffered streaming so
//! files with 20,000 to over 1,000,000 lines are measured in milliseconds with
//! minimal RAM overhead.

use std::collections::BTreeMap;
use std::fs::{self, File};
use std::io::Read;
use std::path::Path;

pub const DEFAULT_LARGE_LINE_THRESHOLD: usize = 20_000;
const CHUNK_BYTES: usize = 1024 * 1024;

pub const SKIP_DIRS: &[&str] = &[
    ".git",
    ".hg",
    ".svn",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    "dist",
    "build",
    "target",
    ".pytest_cache",
];

/// Map a lowercase file extension (without dot) to a programming language name.
pub fn language_for_ext(ext: &str) -> Option<&'static str> {
    match ext {
        "py" | "pyw" => Some("Python"),
        "rs" => Some("Rust"),
        "swift" => Some("Swift"),
        "lua" => Some("Lua"),
        "c" => Some("C"),
        "h" => Some("C/C++ Header"),
        "cpp" | "cc" | "cxx" => Some("C++"),
        "hpp" => Some("C++ Header"),
        "js" | "mjs" | "jsx" => Some("JavaScript"),
        "ts" | "tsx" => Some("TypeScript"),
        "ps1" => Some("PowerShell"),
        "sh" => Some("Shell"),
        "bat" | "cmd" => Some("Batch"),
        "json" => Some("JSON"),
        "toml" => Some("TOML"),
        "yaml" | "yml" => Some("YAML"),
        "md" => Some("Markdown"),
        "html" => Some("HTML"),
        "css" => Some("CSS"),
        _ => None,
    }
}

/// Count newline-separated lines with fixed memory (handles 1M+ line files).
pub fn count_lines_streaming(path: &Path) -> usize {
    let Ok(mut file) = File::open(path) else {
        return 0;
    };
    let file_len = file.metadata().map(|m| m.len()).unwrap_or(0);
    if file_len == 0 {
        return 0;
    }
    let mut buf = vec![0u8; CHUNK_BYTES.min(file_len as usize).max(1)];
    let mut count = 0usize;
    let mut last_byte = b'\n';
    loop {
        match file.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => {
                for &b in &buf[..n] {
                    if b == b'\n' {
                        count += 1;
                    }
                }
                last_byte = buf[n - 1];
            }
            Err(_) => return 0,
        }
    }
    if last_byte != b'\n' {
        count += 1;
    }
    count
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FolderScanReport {
    pub root: String,
    pub total_files: usize,
    pub total_lines: usize,
    pub total_bytes: u64,
    pub languages: BTreeMap<String, usize>,
    pub large_files: Vec<(String, usize)>,
    pub truncated: bool,
}

impl FolderScanReport {
    pub fn to_markdown(&self) -> String {
        let mut out = vec![
            format!("# SkyBlitz Native Folder Scan: `{}`", self.root),
            String::new(),
            format!(
                "- **Files scanned:** {}{}",
                self.total_files,
                if self.truncated { " *(limit reached)*" } else { "" }
            ),
            format!("- **Total lines (streamed):** {}", self.total_lines),
            format!("- **Total size:** {:.2} MB", self.total_bytes as f64 / (1024.0 * 1024.0)),
            String::new(),
            "## Languages".to_string(),
        ];
        if self.languages.is_empty() {
            out.push("- *(No recognized source files)*".to_string());
        } else {
            let mut sorted: Vec<(&String, &usize)> = self.languages.iter().collect();
            sorted.sort_by(|a, b| b.1.cmp(a.1).then_with(|| a.0.cmp(b.0)));
            for (lang, cnt) in sorted {
                out.push(format!("- **{lang}:** {cnt} file(s)"));
            }
        }
        out.push(String::new());
        out.push("## Large Files (>= 20,000 lines)".to_string());
        if self.large_files.is_empty() {
            out.push("- None detected.".to_string());
        } else {
            for (rel, n) in self.large_files.iter().take(20) {
                out.push(format!("- `{rel}` — **{n}** lines"));
            }
        }
        out.join("\n") + "\n"
    }
}

fn walk_dir(
    base: &Path,
    cur: &Path,
    max_files: usize,
    large_threshold: usize,
    rep: &mut FolderScanReport,
) {
    if rep.total_files >= max_files {
        rep.truncated = true;
        return;
    }
    let Ok(entries) = fs::read_dir(cur) else {
        return;
    };
    let mut dirs = Vec::new();
    let mut files = Vec::new();
    for entry in entries.flatten() {
        let p = entry.path();
        if p.is_dir() {
            let name = p.file_name().and_then(|s| s.to_str()).unwrap_or("");
            if !SKIP_DIRS.contains(&name) {
                dirs.push(p);
            }
        } else if p.is_file() {
            files.push(p);
        }
    }
    files.sort();
    dirs.sort();

    for f in files {
        if rep.total_files >= max_files {
            rep.truncated = true;
            return;
        }
        let Ok(meta) = f.metadata() else {
            continue;
        };
        rep.total_files += 1;
        rep.total_bytes += meta.len();

        let ext = f
            .extension()
            .and_then(|s| s.to_str())
            .map(|s| s.to_ascii_lowercase())
            .unwrap_or_default();
        if let Some(lang) = language_for_ext(&ext) {
            *rep.languages.entry(lang.to_string()).or_insert(0) += 1;
            let lines = count_lines_streaming(&f);
            rep.total_lines += lines;
            if lines >= large_threshold {
                let rel = f
                    .strip_prefix(base)
                    .unwrap_or(&f)
                    .to_string_lossy()
                    .replace('\\', "/");
                rep.large_files.push((rel, lines));
            }
        }
    }
    for d in dirs {
        walk_dir(base, &d, max_files, large_threshold, rep);
        if rep.truncated {
            return;
        }
    }
}

/// Scan `root` recursively without loading whole files into RAM.
pub fn scan_folder(
    root: &Path,
    max_files: usize,
    large_line_threshold: usize,
) -> Result<FolderScanReport, String> {
    if !root.is_dir() {
        return Err(format!("not a directory: {}", root.display()));
    }
    let mut rep = FolderScanReport {
        root: root.display().to_string(),
        total_files: 0,
        total_lines: 0,
        total_bytes: 0,
        languages: BTreeMap::new(),
        large_files: Vec::new(),
        truncated: false,
    };
    walk_dir(root, root, max_files, large_line_threshold, &mut rep);
    rep.large_files.sort_by(|a, b| b.1.cmp(&a.1));
    Ok(rep)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scans_multilang_tree_and_streams_large_file() {
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        let root = std::env::temp_dir().join(format!("skyblitz_scan_{nanos}"));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("node_modules")).unwrap();
        fs::write(root.join("main.rs"), "fn main() {}\n").unwrap();
        fs::write(root.join("App.swift"), "import Foundation\nlet x = 1\n").unwrap();
        fs::write(root.join("big.lua"), "a\nb\nc\n").unwrap();
        fs::write(root.join("node_modules/ignored.js"), "x\n").unwrap();

        let rep = scan_folder(&root, 1000, 3).unwrap();
        assert_eq!(rep.total_files, 3);
        assert_eq!(rep.total_lines, 6);
        assert_eq!(rep.languages.get("Rust"), Some(&1));
        assert_eq!(rep.languages.get("Swift"), Some(&1));
        assert_eq!(rep.languages.get("Lua"), Some(&1));
        assert_eq!(rep.large_files, vec![("big.lua".to_string(), 3)]);
        assert!(rep.to_markdown().contains("SkyBlitz Native Folder Scan"));

        let _ = fs::remove_dir_all(&root);
    }
}
