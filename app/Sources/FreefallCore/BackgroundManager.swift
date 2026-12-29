import Foundation

/// Native macOS Background Manager logic for SkyBlitz:
/// process-tree safety protection, Silent End Task planning, and window controls.
public enum BackgroundWindowOp: String, Equatable, Sendable {
    case minimize
    case maximize
    case restore
    case hide
}

public enum BackgroundCommand: Equatable, Sendable {
    case silentEndTask(target: String)
    case windowOp(target: String, op: BackgroundWindowOp)
}

public struct BackgroundProcRow: Equatable, Sendable {
    public let pid: Int32
    public let parentPid: Int32
    public let name: String

    public init(pid: Int32, parentPid: Int32, name: String) {
        self.pid = pid
        self.parentPid = parentPid
        self.name = name
    }
}

public struct SilentEndPlan: Equatable, Sendable {
    public let targetPids: [Int32]
    public let protectedBlocked: Bool
    public let reason: String

    public init(targetPids: [Int32], protectedBlocked: Bool, reason: String) {
        self.targetPids = targetPids
        self.protectedBlocked = protectedBlocked
        self.reason = reason
    }
}

public enum BackgroundManager {
    public static let protectedProcesses: Set<String> = [
        "skyblitz", "freefall", "freefallapp", "freefall-client",
        "kernel_task", "launchd", "windowserver", "loginwindow", "finder", "dock", "systemuiserver",
    ]

    public static func isProtectedName(_ name: String) -> Bool {
        let base = URL(fileURLWithPath: name.trimmingCharacters(in: .whitespacesAndNewlines))
            .lastPathComponent
            .lowercased()
            .replacingOccurrences(of: ".app", with: "")
        guard !base.isEmpty else { return false }
        return protectedProcesses.contains(base)
    }

    public static func ancestorPids(table: [BackgroundProcRow], seedPid: Int32) -> Set<Int32> {
        var ppidMap: [Int32: Int32] = [:]
        for row in table {
            ppidMap[row.pid] = row.parentPid
        }
        var out: Set<Int32> = [seedPid]
        var cur = seedPid
        for _ in 0..<32 {
            guard let parent = ppidMap[cur], parent > 1, !out.contains(parent) else { break }
            out.insert(parent)
            cur = parent
        }
        return out
    }

    public static func expandProcessTree(seeds: [Int32], table: [BackgroundProcRow]) -> [Int32] {
        var children: [Int32: [Int32]] = [:]
        for row in table {
            children[row.parentPid, default: []].append(row.pid)
        }
        var visited: Set<Int32> = []
        var stack = seeds
        while let pid = stack.popLast() {
            if visited.insert(pid).inserted, let ch = children[pid] {
                stack.append(contentsOf: ch)
            }
        }
        return visited.sorted()
    }

    public static func planSilentEndTask(
        target: String,
        table: [BackgroundProcRow],
        protectedPids: Set<Int32> = [],
        selfPid: Int32
    ) -> SilentEndPlan {
        let clean = target.trimmingCharacters(in: CharacterSet(charactersIn: " \"'"))
        guard !clean.isEmpty else {
            return SilentEndPlan(targetPids: [], protectedBlocked: false, reason: "empty target")
        }

        var protected = protectedPids.union(ancestorPids(table: table, seedPid: selfPid))
        var nameByPid: [Int32: String] = [:]
        for row in table {
            nameByPid[row.pid] = row.name
            if isProtectedName(row.name) {
                protected.insert(row.pid)
            }
        }

        if let pid = Int32(clean) {
            if protected.contains(pid) {
                return SilentEndPlan(targetPids: [], protectedBlocked: true, reason: "protected PID \(pid)")
            }
            let tree = expandProcessTree(seeds: [pid], table: table).filter { !protected.contains($0) }
            return SilentEndPlan(targetPids: tree, protectedBlocked: false, reason: "pid match")
        }

        if isProtectedName(clean) {
            return SilentEndPlan(targetPids: [], protectedBlocked: true, reason: "protected app '\(clean)'")
        }

        let want = clean.lowercased().replacingOccurrences(of: ".app", with: "")
        let seeds = table.filter { row in
            !protected.contains(row.pid)
                && row.name.lowercased().replacingOccurrences(of: ".app", with: "") == want
        }.map(\.pid)
        guard !seeds.isEmpty else {
            return SilentEndPlan(targetPids: [], protectedBlocked: false, reason: "no running instances for \(clean)")
        }
        let tree = expandProcessTree(seeds: seeds, table: table).filter { !protected.contains($0) }
        return SilentEndPlan(targetPids: tree, protectedBlocked: false, reason: "app match")
    }

    public static func parseCommand(_ text: String) -> BackgroundCommand? {
        let norm = text
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: CharacterSet(charactersIn: ".!?"))
            .split(whereSeparator: \.isWhitespace)
            .joined(separator: " ")
        guard !norm.isEmpty, norm.count <= 160 else { return nil }
        let low = norm.lowercased()

        for prefix in [
            "silent end task ", "silently end task ", "silently close ", "silent close ",
            "silent kill ", "silent stop ", "bg end task ", "end task ",
        ] {
            if low.hasPrefix(prefix) {
                var target = String(norm.dropFirst(prefix.count)).trimmingCharacters(in: .whitespaces)
                if target.lowercased().hasPrefix("pid ") {
                    let rest = target.dropFirst(4).trimmingCharacters(in: .whitespaces)
                    if !rest.isEmpty && rest.allSatisfy(\.isNumber) {
                        target = String(rest)
                    }
                }
                if !target.isEmpty {
                    return .silentEndTask(target: target)
                }
            }
        }

        let opMap: [(String, BackgroundWindowOp)] = [
            ("maximize ", .maximize),
            ("restore ", .restore),
            ("bg minimize ", .minimize),
            ("bg maximize ", .maximize),
            ("bg restore ", .restore),
            ("bg hide ", .hide),
        ]
        for (prefix, op) in opMap where low.hasPrefix(prefix) {
            var target = String(norm.dropFirst(prefix.count)).trimmingCharacters(in: .whitespaces)
            if target.lowercased().hasPrefix("the ") {
                target = String(target.dropFirst(4)).trimmingCharacters(in: .whitespaces)
            }
            if target.lowercased().hasSuffix(" window") {
                target = String(target.dropLast(7)).trimmingCharacters(in: .whitespaces)
            }
            if !target.isEmpty {
                return .windowOp(target: target, op: op)
            }
        }
        return nil
    }
}
