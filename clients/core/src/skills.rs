//! Native Rust custom `skill.md` loader and multi-skill instruction manager.
//!
//! Imports, validates, enables/disables, and stitches user-defined `skill.md`
//! instruction sets with bounded character budgets for SkyBlitz agents.

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

/// Hard ceiling (128 KB) per imported `skill.md` file.
pub const MAX_SKILL_BYTES: usize = 128 * 1024;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SkillRecord {
    pub slug: String,
    pub name: String,
    pub description: String,
    pub path: PathBuf,
    pub enabled: bool,
    pub body: String,
}

/// Convert an arbitrary skill name into a clean lowercase filesystem slug.
pub fn slugify(value: &str) -> String {
    let mut out = String::with_capacity(value.len().min(64));
    let mut prev_dash = true;
    for ch in value.trim().chars() {
        let lower = ch.to_ascii_lowercase();
        if lower.is_ascii_alphanumeric() || lower == '_' {
            out.push(lower);
            prev_dash = false;
        } else if !prev_dash {
            out.push('-');
            prev_dash = true;
        }
        if out.len() >= 64 {
            break;
        }
    }
    let trimmed = out.trim_matches(|c| c == '-' || c == '_').to_string();
    if trimmed.is_empty() {
        "custom-skill".to_string()
    } else {
        trimmed
    }
}

/// Extract optional YAML-style frontmatter (`name` and `description`) plus body.
pub fn parse_frontmatter(text: &str, fallback_name: &str) -> (String, String, String) {
    let normalized = text.replace("\r\n", "\n");
    let mut name = fallback_name.trim().to_string();
    if name.is_empty() {
        name = "Custom Skill".to_string();
    }
    let mut description = String::new();
    let mut body = normalized.trim().to_string();

    if let Some(rest) = normalized.strip_prefix("---\n")
        && let Some(end_idx) = rest.find("\n---")
    {
        let meta = &rest[..end_idx];
        let after = &rest[end_idx + 4..];
        body = after.trim_start_matches(['\n', '-']).trim().to_string();
        for line in meta.lines() {
            if let Some((k, v)) = line.split_once(':') {
                let key = k.trim().to_ascii_lowercase();
                let val = v.trim().trim_matches(|c| c == '"' || c == '\'');
                if key == "name" && !val.is_empty() {
                    name = val.to_string();
                } else if key == "description" && !val.is_empty() {
                    description = val.to_string();
                }
            }
        }
    }
    (name, description, body)
}

/// File-backed registry managing multiple `skill.md` files in a directory.
#[derive(Debug, Clone)]
pub struct SkillRegistry {
    skills_dir: PathBuf,
    state_file: PathBuf,
}

impl SkillRegistry {
    pub fn new(skills_dir: impl Into<PathBuf>) -> Self {
        let dir = skills_dir.into();
        let state_file = dir.join("_state.json");
        Self {
            skills_dir: dir,
            state_file,
        }
    }

    pub fn skills_dir(&self) -> &Path {
        &self.skills_dir
    }

    fn load_state(&self) -> BTreeMap<String, bool> {
        let Ok(raw) = fs::read_to_string(&self.state_file) else {
            return BTreeMap::new();
        };
        serde_json::from_str::<BTreeMap<String, bool>>(&raw).unwrap_or_default()
    }

    fn save_state(&self, state: &BTreeMap<String, bool>) -> Result<(), String> {
        fs::create_dir_all(&self.skills_dir).map_err(|e| format!("create skills dir: {e}"))?;
        let json = serde_json::to_string_pretty(state).map_err(|e| format!("serialize state: {e}"))?;
        fs::write(&self.state_file, json).map_err(|e| format!("write state: {e}"))
    }

    pub fn import_skill(&self, source: impl AsRef<Path>, enabled: bool) -> Result<SkillRecord, String> {
        let src = source.as_ref();
        if !src.is_file() {
            return Err(format!("skill file not found: {}", src.display()));
        }
        let bytes = fs::read(src).map_err(|e| format!("read skill: {e}"))?;
        if bytes.len() > MAX_SKILL_BYTES {
            return Err(format!("skill file exceeds {} KB limit", MAX_SKILL_BYTES / 1024));
        }
        let text = String::from_utf8_lossy(&bytes).trim().to_string();
        if text.is_empty() {
            return Err("skill file is empty".to_string());
        }

        let fallback = if src
            .file_name()
            .and_then(|n| n.to_str())
            .is_some_and(|n| n.eq_ignore_ascii_case("skill.md"))
        {
            src.parent()
                .and_then(|p| p.file_name())
                .and_then(|n| n.to_str())
                .unwrap_or("Custom Skill")
        } else {
            src.file_stem().and_then(|n| n.to_str()).unwrap_or("Custom Skill")
        };

        let (name, description, body) = parse_frontmatter(&text, fallback);
        let slug = slugify(&name);

        fs::create_dir_all(&self.skills_dir).map_err(|e| format!("create skills dir: {e}"))?;
        let dest = self.skills_dir.join(format!("{slug}.md"));
        fs::write(&dest, &text).map_err(|e| format!("write skill: {e}"))?;

        let mut state = self.load_state();
        state.insert(slug.clone(), enabled);
        self.save_state(&state)?;

        Ok(SkillRecord {
            slug,
            name,
            description,
            path: dest,
            enabled,
            body,
        })
    }

    pub fn list_skills(&self) -> Vec<SkillRecord> {
        let Ok(entries) = fs::read_dir(&self.skills_dir) else {
            return Vec::new();
        };
        let state = self.load_state();
        let mut paths: Vec<PathBuf> = entries
            .filter_map(|e| e.ok().map(|d| d.path()))
            .filter(|p| p.is_file() && p.extension().is_some_and(|x| x.eq_ignore_ascii_case("md")))
            .collect();
        paths.sort();

        let mut out = Vec::with_capacity(paths.len());
        for p in paths {
            let Ok(text) = fs::read_to_string(&p) else {
                continue;
            };
            let slug = p
                .file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or("custom-skill")
                .to_string();
            let (name, description, body) = parse_frontmatter(&text, &slug);
            let enabled = state.get(&slug).copied().unwrap_or(true);
            out.push(SkillRecord {
                slug,
                name,
                description,
                path: p,
                enabled,
                body,
            });
        }
        out
    }

    pub fn set_enabled(&self, slug: &str, enabled: bool) -> Result<bool, String> {
        let clean = slugify(slug);
        let dest = self.skills_dir.join(format!("{clean}.md"));
        if !dest.is_file() {
            return Ok(false);
        }
        let mut state = self.load_state();
        state.insert(clean, enabled);
        self.save_state(&state)?;
        Ok(true)
    }

    pub fn remove_skill(&self, slug: &str) -> Result<bool, String> {
        let clean = slugify(slug);
        let dest = self.skills_dir.join(format!("{clean}.md"));
        if !dest.is_file() {
            return Ok(false);
        }
        fs::remove_file(&dest).map_err(|e| format!("remove skill: {e}"))?;
        let mut state = self.load_state();
        state.remove(&clean);
        self.save_state(&state)?;
        Ok(true)
    }

    pub fn active_instructions(&self, max_chars: usize) -> String {
        let mut parts = Vec::new();
        let mut used = 0usize;
        for rec in self.list_skills() {
            if !rec.enabled || rec.body.is_empty() {
                continue;
            }
            let chunk = format!("### Skill: {}\n{}\n", rec.name, rec.body);
            if used + chunk.len() > max_chars {
                let remaining = max_chars.saturating_sub(used);
                if remaining > 64 {
                    let slice: String = chunk.chars().take(remaining).collect();
                    parts.push(format!("{}\n...", slice.trim_end()));
                }
                break;
            }
            used += chunk.len();
            parts.push(chunk);
        }
        parts.join("\n").trim().to_string()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(tag: &str) -> PathBuf {
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        let dir = std::env::temp_dir().join(format!("skyblitz_skills_{tag}_{nanos}"));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn imports_toggles_and_removes_skill_md() {
        let root = temp_dir("life");
        let src = root.join("gaming.md");
        fs::write(
            &src,
            "---\nname: Gaming Mode\ndescription: Low-latency tweaks\n---\nKill background updaters.\n",
        )
        .unwrap();

        let reg = SkillRegistry::new(root.join("store"));
        let rec = reg.import_skill(&src, true).unwrap();
        assert_eq!(rec.slug, "gaming-mode");
        assert_eq!(rec.name, "Gaming Mode");
        assert_eq!(rec.description, "Low-latency tweaks");
        assert!(reg.active_instructions(4000).contains("Kill background updaters."));

        assert!(reg.set_enabled(&rec.slug, false).unwrap());
        assert!(reg.active_instructions(4000).is_empty());

        assert!(reg.set_enabled(&rec.slug, true).unwrap());
        assert_eq!(reg.list_skills().len(), 1);
        assert!(reg.remove_skill(&rec.slug).unwrap());
        assert!(reg.list_skills().is_empty());

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn enforces_max_chars_budget() {
        let root = temp_dir("budget");
        let src = root.join("big.md");
        let body = "x".repeat(500);
        fs::write(&src, format!("---\nname: Big Skill\n---\n{body}")).unwrap();
        let reg = SkillRegistry::new(root.join("store"));
        reg.import_skill(&src, true).unwrap();

        let out = reg.active_instructions(120);
        assert!(out.len() <= 130);
        assert!(out.ends_with("..."));

        let _ = fs::remove_dir_all(&root);
    }
}
