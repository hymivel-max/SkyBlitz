import Foundation

/// Custom `skill.md` loader & multi-skill instruction manager for SkyBlitz (Swift).
///
/// Mirrors the Python (`skill_loader.py`) and Rust (`skills.rs`) registries so
/// macOS clients can import, validate, toggle, and combine user-defined skills.
public enum SkillError: Error, Equatable, Sendable {
    case notFound(String)
    case tooLarge(Int)
    case empty
}

public struct SkillRecord: Equatable, Sendable {
    public let slug: String
    public let name: String
    public let description: String
    public let path: URL
    public let enabled: Bool
    public let body: String

    public init(slug: String, name: String, description: String, path: URL, enabled: Bool, body: String) {
        self.slug = slug
        self.name = name
        self.description = description
        self.path = path
        self.enabled = enabled
        self.body = body
    }
}

public final class SkillRegistry: @unchecked Sendable {
    public static let maxSkillBytes = 128 * 1024

    public let skillsDirectory: URL
    private let stateURL: URL
    private let lock = NSLock()
    private let fm = FileManager.default

    public init(skillsDirectory: URL) {
        self.skillsDirectory = skillsDirectory
        self.stateURL = skillsDirectory.appendingPathComponent("_state.json")
    }

    public static func slugify(_ value: String) -> String {
        let lower = value.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        var out = ""
        var prevDash = true
        for scalar in lower.unicodeScalars {
            let isAlnum = (scalar.value >= 97 && scalar.value <= 122) || (scalar.value >= 48 && scalar.value <= 57)
            if isAlnum || scalar == "_" {
                out.unicodeScalars.append(scalar)
                prevDash = false
            } else if !prevDash {
                out.append("-")
                prevDash = true
            }
            if out.count >= 64 { break }
        }
        let trimmed = out.trimmingCharacters(in: CharacterSet(charactersIn: "-_"))
        return trimmed.isEmpty ? "custom-skill" : trimmed
    }

    public static func parseFrontmatter(_ text: String, fallbackName: String) -> (name: String, description: String, body: String) {
        let normalized = text.replacingOccurrences(of: "\r\n", with: "\n")
        var name = fallbackName.trimmingCharacters(in: .whitespacesAndNewlines)
        if name.isEmpty { name = "Custom Skill" }
        var description = ""
        var body = normalized.trimmingCharacters(in: .whitespacesAndNewlines)

        if normalized.hasPrefix("---\n") {
            let afterStart = normalized.dropFirst(4)
            if let endRange = afterStart.range(of: "\n---") {
                let meta = String(afterStart[..<endRange.lowerBound])
                let rest = String(afterStart[endRange.upperBound...])
                body = rest.trimmingCharacters(in: CharacterSet(charactersIn: "\n- \t"))
                for line in meta.split(separator: "\n", omittingEmptySubsequences: false) {
                    guard let colon = line.firstIndex(of: ":") else { continue }
                    let key = line[..<colon].trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
                    let rawVal = line[line.index(after: colon)...].trimmingCharacters(in: .whitespacesAndNewlines)
                    let val = rawVal.trimmingCharacters(in: CharacterSet(charactersIn: "\"'"))
                    if key == "name", !val.isEmpty {
                        name = val
                    } else if key == "description", !val.isEmpty {
                        description = val
                    }
                }
            }
        }
        return (name, description, body)
    }

    @discardableResult
    public func importSkill(from source: URL, enabled: Bool = true) throws -> SkillRecord {
        guard fm.fileExists(atPath: source.path) else {
            throw SkillError.notFound(source.path)
        }
        let data = try Data(contentsOf: source)
        if data.count > Self.maxSkillBytes {
            throw SkillError.tooLarge(data.count)
        }
        let text = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
        if text.isEmpty {
            throw SkillError.empty
        }

        let fallback = source.lastPathComponent.lowercased() == "skill.md"
            ? source.deletingLastPathComponent().lastPathComponent
            : source.deletingPathExtension().lastPathComponent
        let parsed = Self.parseFrontmatter(text, fallbackName: fallback)
        let slug = Self.slugify(parsed.name)

        lock.lock()
        defer { lock.unlock() }
        try fm.createDirectory(at: skillsDirectory, withIntermediateDirectories: true)
        let dest = skillsDirectory.appendingPathComponent("\(slug).md")
        try text.write(to: dest, atomically: true, encoding: .utf8)
        var state = loadState()
        state[slug] = enabled
        try saveState(state)

        return SkillRecord(
            slug: slug,
            name: parsed.name,
            description: parsed.description,
            path: dest,
            enabled: enabled,
            body: parsed.body
        )
    }

    public func listSkills() -> [SkillRecord] {
        lock.lock()
        defer { lock.unlock() }
        guard let urls = try? fm.contentsOfDirectory(at: skillsDirectory, includingPropertiesForKeys: nil) else {
            return []
        }
        let state = loadState()
        return urls
            .filter { $0.pathExtension.lowercased() == "md" }
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
            .compactMap { url in
                guard let text = try? String(contentsOf: url, encoding: .utf8) else { return nil }
                let slug = url.deletingPathExtension().lastPathComponent
                let parsed = Self.parseFrontmatter(text, fallbackName: slug)
                return SkillRecord(
                    slug: slug,
                    name: parsed.name,
                    description: parsed.description,
                    path: url,
                    enabled: state[slug] ?? true,
                    body: parsed.body
                )
            }
    }

    @discardableResult
    public func setEnabled(slug: String, _ enabled: Bool) -> Bool {
        let clean = Self.slugify(slug)
        lock.lock()
        defer { lock.unlock() }
        let dest = skillsDirectory.appendingPathComponent("\(clean).md")
        guard fm.fileExists(atPath: dest.path) else { return false }
        var state = loadState()
        state[clean] = enabled
        try? saveState(state)
        return true
    }

    @discardableResult
    public func removeSkill(slug: String) -> Bool {
        let clean = Self.slugify(slug)
        lock.lock()
        defer { lock.unlock() }
        let dest = skillsDirectory.appendingPathComponent("\(clean).md")
        guard fm.fileExists(atPath: dest.path) else { return false }
        try? fm.removeItem(at: dest)
        var state = loadState()
        state.removeValue(forKey: clean)
        try? saveState(state)
        return true
    }

    public func activeInstructions(maxChars: Int = 8000) -> String {
        var chunks: [String] = []
        var used = 0
        for rec in listSkills() where rec.enabled && !rec.body.isEmpty {
            let chunk = "### Skill: \(rec.name)\n\(rec.body)\n"
            if used + chunk.count > maxChars {
                let remaining = max(0, maxChars - used)
                if remaining > 64 {
                    let prefix = String(chunk.prefix(remaining)).trimmingCharacters(in: .whitespacesAndNewlines)
                    chunks.append("\(prefix)\n...")
                }
                break
            }
            used += chunk.count
            chunks.append(chunk)
        }
        return chunks.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func loadState() -> [String: Bool] {
        guard let data = try? Data(contentsOf: stateURL),
              let decoded = try? JSONDecoder().decode([String: Bool].self, from: data) else {
            return [:]
        }
        return decoded
    }

    private func saveState(_ state: [String: Bool]) throws {
        try fm.createDirectory(at: skillsDirectory, withIntermediateDirectories: true)
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        let data = try encoder.encode(state)
        try data.write(to: stateURL, options: .atomic)
    }
}
