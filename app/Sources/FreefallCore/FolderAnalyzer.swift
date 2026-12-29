import Foundation

/// Constant-memory streaming folder analyzer & language classifier for SkyBlitz.
///
/// Mirrors `folder_analyzer.py` and `folder_scan.rs` so files with 20k to 1M+
/// lines are counted via buffered chunk reads without loading them into memory.
public struct FolderAnalysisReport: Equatable, Sendable {
    public struct LargeFile: Equatable, Sendable {
        public let relativePath: String
        public let lines: Int

        public init(relativePath: String, lines: Int) {
            self.relativePath = relativePath
            self.lines = lines
        }
    }

    public let rootPath: String
    public var totalFiles: Int = 0
    public var totalLines: Int = 0
    public var totalBytes: UInt64 = 0
    public var languages: [String: Int] = [:]
    public var largeFiles: [LargeFile] = []
    public var truncated: Bool = false

    public init(rootPath: String) {
        self.rootPath = rootPath
    }

    public func toMarkdown() -> String {
        var out: [String] = [
            "# SkyBlitz Swift Folder Scan: `\(rootPath)`",
            "",
            "- **Files scanned:** \(totalFiles)\(truncated ? " *(limit reached)*" : "")",
            "- **Total lines (streamed):** \(totalLines)",
            String(format: "- **Total size:** %.2f MB", Double(totalBytes) / (1024.0 * 1024.0)),
            "",
            "## Languages",
        ]
        if languages.isEmpty {
            out.append("- *(No recognized source files)*")
        } else {
            let sorted = languages.sorted { $0.value != $1.value ? $0.value > $1.value : $0.key < $1.key }
            for (lang, count) in sorted {
                out.append("- **\(lang):** \(count) file(s)")
            }
        }
        out.append("")
        out.append("## Large Files (>= 20,000 lines)")
        if largeFiles.isEmpty {
            out.append("- None detected.")
        } else {
            for item in largeFiles.prefix(20) {
                out.append("- `\(item.relativePath)` — **\(item.lines)** lines")
            }
        }
        return out.joined(separator: "\n") + "\n"
    }
}

public enum FolderAnalyzer {
    public static let skipDirectories: Set<String> = [
        ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv", "dist", "build", "target", ".build",
    ]

    public static let extensionLanguages: [String: String] = [
        "swift": "Swift",
        "rs": "Rust",
        "py": "Python",
        "pyw": "Python",
        "lua": "Lua",
        "c": "C",
        "h": "C/C++ Header",
        "cpp": "C++",
        "cc": "C++",
        "hpp": "C++ Header",
        "js": "JavaScript",
        "mjs": "JavaScript",
        "ts": "TypeScript",
        "tsx": "TypeScript",
        "jsx": "JavaScript",
        "sh": "Shell",
        "ps1": "PowerShell",
        "json": "JSON",
        "toml": "TOML",
        "md": "Markdown",
    ]

    /// Count newline-separated lines with fixed memory (`chunkBytes` buffer).
    public static func countLinesStreaming(at url: URL, chunkBytes: Int = 1024 * 1024) -> Int {
        guard let handle = try? FileHandle(forReadingFrom: url) else { return 0 }
        defer { try? handle.close() }

        var count = 0
        var sawBytes = false
        var lastByte: UInt8 = 10
        while true {
            let data: Data
            do {
                data = try handle.read(upToCount: max(1, chunkBytes)) ?? Data()
            } catch {
                return 0
            }
            if data.isEmpty { break }
            sawBytes = true
            for byte in data where byte == 10 {
                count += 1
            }
            if let last = data.last {
                lastByte = last
            }
        }
        if sawBytes && lastByte != 10 {
            count += 1
        }
        return count
    }

    public static func analyze(
        root: URL,
        maxFiles: Int = 5000,
        largeLineThreshold: Int = 20_000
    ) throws -> FolderAnalysisReport {
        var isDir: ObjCBool = false
        let fm = FileManager.default
        guard fm.fileExists(atPath: root.path, isDirectory: &isDir), isDir.boolValue else {
            throw NSError(domain: "SkyBlitz.FolderAnalyzer", code: 1, userInfo: [NSLocalizedDescriptionKey: "Not a directory"])
        }

        let resolvedRoot = root.resolvingSymlinksInPath()
        var report = FolderAnalysisReport(rootPath: resolvedRoot.path)
        let keys: [URLResourceKey] = [.isDirectoryKey, .isRegularFileKey, .fileSizeKey]
        guard let enumerator = fm.enumerator(at: resolvedRoot, includingPropertiesForKeys: keys, options: []) else {
            return report
        }

        for case let fileURL as URL in enumerator {
            let rv = try? fileURL.resourceValues(forKeys: Set(keys))
            if rv?.isDirectory == true {
                if skipDirectories.contains(fileURL.lastPathComponent) {
                    enumerator.skipDescendants()
                }
                continue
            }
            guard rv?.isRegularFile == true else { continue }
            if report.totalFiles >= maxFiles {
                report.truncated = true
                break
            }

            let size = UInt64(max(0, rv?.fileSize ?? 0))
            report.totalFiles += 1
            report.totalBytes += size

            let ext = fileURL.pathExtension.lowercased()
            if let lang = extensionLanguages[ext] {
                report.languages[lang, default: 0] += 1
                let lines = countLinesStreaming(at: fileURL)
                report.totalLines += lines
                if lines >= largeLineThreshold {
                    let rel = fileURL.path
                        .replacingOccurrences(of: resolvedRoot.path + "/", with: "")
                    report.largeFiles.append(FolderAnalysisReport.LargeFile(relativePath: rel, lines: lines))
                }
            }
        }
        report.largeFiles.sort { $0.lines > $1.lines }
        return report
    }
}
