//! Native Windows Silent End Task planner, self/OS protection, and window
//! operation parser for SkyBlitz's Background Manager.
//!
//! Pure OS-neutral decision logic tested directly on every platform; Win32
//! calls live in [`crate::win::system_ops`].

use std::collections::{HashMap, HashSet};

pub const PROTECTED_EXES: &[&str] = &[
    "skyblitz.exe",
    "freefall.exe",
    "python.exe",
    "pythonw.exe",
    "py.exe",
    "system",
    "system idle process",
    "registry",
    "memory compression",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "services.exe",
    "lsass.exe",
    "winlogon.exe",
    "dwm.exe",
    "svchost.exe",
    "explorer.exe",
    "sihost.exe",
    "fontdrvhost.exe",
];

pub const PROTECTED_ALIASES: &[&str] = &[
    "skyblitz",
    "freefall",
    "self",
    "myself",
    "this app",
    "skyblitz app",
    "skyblitz gui",
    "skyblitz brain",
    "brain",
    "python",
    "pythonw",
    "explorer",
    "windows",
    "system",
    "dwm",
    "csrss",
    "lsass",
    "winlogon",
    "services",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum WindowControlOp {
    Minimize,
    Maximize,
    Restore,
    Hide,
    ShowBackground,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum BgCommand {
    SilentEndTask { target: String },
    WindowOp { target: String, op: WindowControlOp },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProcRow {
    pub pid: u32,
    pub parent_pid: u32,
    pub exe: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SilentReapPlan {
    pub target_pids: Vec<u32>,
    pub protected_blocked: bool,
    pub reason: String,
}

pub fn is_protected_exe(exe: &str) -> bool {
    let low = exe.trim().to_ascii_lowercase();
    if low.is_empty() {
        return false;
    }
    let name = low.rsplit(['\\', '/']).next().unwrap_or(&low);
    PROTECTED_EXES.contains(&name) || PROTECTED_ALIASES.contains(&name)
}

pub fn is_protected_alias(target: &str) -> bool {
    let norm = target
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .to_ascii_lowercase();
    if norm.is_empty() {
        return false;
    }
    PROTECTED_ALIASES.contains(&norm.as_str()) || is_protected_exe(&norm)
}

/// Collect `self_pid` and all ancestor PIDs so SkyBlitz never kills its host.
pub fn ancestor_pids(table: &[ProcRow], seed_pid: u32) -> HashSet<u32> {
    let ppid_map: HashMap<u32, u32> = table.iter().map(|r| (r.pid, r.parent_pid)).collect();
    let mut out = HashSet::from([seed_pid]);
    let mut cur = seed_pid;
    for _ in 0..32 {
        let Some(&parent) = ppid_map.get(&cur) else {
            break;
        };
        if parent <= 4 || !out.insert(parent) {
            break;
        }
        cur = parent;
    }
    out
}

/// Expand `seeds` to all descendant PIDs while pruning any protected PIDs.
pub fn expand_process_tree(seeds: &[u32], table: &[ProcRow]) -> Vec<u32> {
    let mut children: HashMap<u32, Vec<u32>> = HashMap::new();
    for row in table {
        children.entry(row.parent_pid).or_default().push(row.pid);
    }
    let mut visited = HashSet::new();
    let mut stack = seeds.to_vec();
    while let Some(pid) = stack.pop() {
        if visited.insert(pid)
            && let Some(ch) = children.get(&pid)
        {
            stack.extend(ch.iter().copied());
        }
    }
    let mut out: Vec<u32> = visited.into_iter().collect();
    out.sort_unstable();
    out
}

/// Resolve matching PIDs and descendant child trees for a Silent End Task
/// operation (skipping `WM_CLOSE` completely to avoid popups or focus changes).
pub fn plan_silent_end_task(
    target: &str,
    table: &[ProcRow],
    protected_pids: &HashSet<u32>,
    self_pid: u32,
) -> SilentReapPlan {
    let clean = target.trim().trim_matches(|c| c == '"' || c == '\'');
    if clean.is_empty() {
        return SilentReapPlan {
            target_pids: Vec::new(),
            protected_blocked: false,
            reason: "empty target".into(),
        };
    }

    let mut protected = protected_pids.clone();
    protected.extend(ancestor_pids(table, self_pid));
    let exe_by_pid: HashMap<u32, &str> = table.iter().map(|r| (r.pid, r.exe.as_str())).collect();

    if let Ok(pid) = clean.parse::<u32>() {
        let exe = exe_by_pid.get(&pid).copied().unwrap_or("");
        if protected.contains(&pid) || is_protected_exe(exe) {
            return SilentReapPlan {
                target_pids: Vec::new(),
                protected_blocked: true,
                reason: format!("protected PID {pid}"),
            };
        }
        let tree: Vec<u32> = expand_process_tree(&[pid], table)
            .into_iter()
            .filter(|p| !protected.contains(p) && !exe_by_pid.get(p).is_some_and(|e| is_protected_exe(e)))
            .collect();
        return SilentReapPlan {
            target_pids: tree,
            protected_blocked: false,
            reason: "pid match".into(),
        };
    }

    if is_protected_alias(clean) {
        return SilentReapPlan {
            target_pids: Vec::new(),
            protected_blocked: true,
            reason: format!("protected app '{clean}'"),
        };
    }

    let want_exe = if clean.to_ascii_lowercase().ends_with(".exe") {
        clean.to_ascii_lowercase()
    } else {
        format!("{}.exe", clean.to_ascii_lowercase())
    };
    let seeds: Vec<u32> = table
        .iter()
        .filter(|r| r.exe.eq_ignore_ascii_case(&want_exe))
        .filter(|r| !protected.contains(&r.pid) && !is_protected_exe(&r.exe))
        .map(|r| r.pid)
        .collect();
    if seeds.is_empty() {
        return SilentReapPlan {
            target_pids: Vec::new(),
            protected_blocked: false,
            reason: format!("no running instances for {clean}"),
        };
    }
    let tree: Vec<u32> = expand_process_tree(&seeds, table)
        .into_iter()
        .filter(|p| !protected.contains(p) && !exe_by_pid.get(p).is_some_and(|e| is_protected_exe(e)))
        .collect();
    SilentReapPlan {
        target_pids: tree,
        protected_blocked: false,
        reason: "exe match".into(),
    }
}

/// Parse fast local Silent End Task and direct window-control commands.
pub fn parse_bg_command(text: &str) -> Option<BgCommand> {
    let norm = text
        .trim()
        .trim_end_matches(['.', '!', '?'])
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    if norm.is_empty() || norm.len() > 160 {
        return None;
    }
    let low = norm.to_ascii_lowercase();

    for prefix in [
        "silent end task ",
        "silently end task ",
        "silently close ",
        "silent close ",
        "silent kill ",
        "silent stop ",
        "bg end task ",
        "end task ",
    ] {
        if let Some(rest) = low.strip_prefix(prefix) {
            let mut target = norm[prefix.len()..].trim();
            if let Some(pid_part) = rest.strip_prefix("pid ")
                && pid_part.trim().chars().all(|c| c.is_ascii_digit())
            {
                target = pid_part.trim();
            }
            if !target.is_empty() {
                return Some(BgCommand::SilentEndTask {
                    target: target.to_string(),
                });
            }
        }
    }

    for (verb, op) in [
        ("maximize ", WindowControlOp::Maximize),
        ("restore ", WindowControlOp::Restore),
        ("bg minimize ", WindowControlOp::Minimize),
        ("bg maximize ", WindowControlOp::Maximize),
        ("bg restore ", WindowControlOp::Restore),
        ("bg hide ", WindowControlOp::Hide),
    ] {
        if low.starts_with(verb) {
            let mut target = norm[verb.len()..].trim();
            if target.to_ascii_lowercase().starts_with("the ") {
                target = target[4..].trim();
            }
            if target.to_ascii_lowercase().ends_with(" window") {
                target = target[..target.len() - 7].trim();
            }
            if !target.is_empty() {
                return Some(BgCommand::WindowOp {
                    target: target.to_string(),
                    op,
                });
            }
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample_table() -> Vec<ProcRow> {
        vec![
            ProcRow {
                pid: 4,
                parent_pid: 0,
                exe: "System".into(),
            },
            ProcRow {
                pid: 100,
                parent_pid: 4,
                exe: "explorer.exe".into(),
            },
            ProcRow {
                pid: 200,
                parent_pid: 100,
                exe: "skyblitz.exe".into(),
            },
            ProcRow {
                pid: 300,
                parent_pid: 100,
                exe: "utorrent.exe".into(),
            },
            ProcRow {
                pid: 301,
                parent_pid: 300,
                exe: "utweb_helper.exe".into(),
            },
        ]
    }

    #[test]
    fn protects_skyblitz_ancestors_and_os() {
        let table = sample_table();
        let blocked_self = plan_silent_end_task("skyblitz", &table, &HashSet::new(), 200);
        assert!(blocked_self.protected_blocked);
        assert!(blocked_self.target_pids.is_empty());

        let blocked_os = plan_silent_end_task("100", &table, &HashSet::new(), 200);
        assert!(blocked_os.protected_blocked);
        assert!(blocked_os.target_pids.is_empty());
    }

    #[test]
    fn expands_utorrent_process_tree_for_silent_end_task() {
        let table = sample_table();
        let plan = plan_silent_end_task("utorrent", &table, &HashSet::new(), 200);
        assert!(!plan.protected_blocked);
        assert_eq!(plan.target_pids, vec![300, 301]);
    }

    #[test]
    fn parses_silent_end_and_maximize_commands() {
        assert_eq!(
            parse_bg_command("silent end task uTorrent"),
            Some(BgCommand::SilentEndTask {
                target: "uTorrent".into()
            })
        );
        assert_eq!(
            parse_bg_command("maximize the Task Manager window"),
            Some(BgCommand::WindowOp {
                target: "Task Manager".into(),
                op: WindowControlOp::Maximize,
            })
        );
    }
}
