import Foundation
import Testing
@testable import FreefallCore

@Suite struct SkyBlitzCoreUpgradesTests {
    @Test func importsTogglesAndRemovesSkillFiles() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("sb-skills-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }

        let src = root.appendingPathComponent("focus.md")
        try """
        ---
        name: Deep Focus
        description: Keep windows tidy
        ---
        Minimize distractions first.
        """.write(to: src, atomically: true, encoding: .utf8)

        let reg = SkillRegistry(skillsDirectory: root.appendingPathComponent("store"))
        let rec = try reg.importSkill(from: src)
        #expect(rec.slug == "deep-focus")
        #expect(rec.name == "Deep Focus")
        #expect(reg.activeInstructions().contains("Minimize distractions first."))

        #expect(reg.setEnabled(slug: rec.slug, false))
        #expect(reg.activeInstructions().isEmpty)

        #expect(reg.setEnabled(slug: rec.slug, true))
        #expect(reg.listSkills().count == 1)
        #expect(reg.removeSkill(slug: rec.slug))
        #expect(reg.listSkills().isEmpty)
    }

    @Test func scansFolderAndCountsLinesStreaming() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("sb-scan-\(UUID().uuidString)")
        let ignored = root.appendingPathComponent(".git")
        try FileManager.default.createDirectory(at: ignored, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }

        try "import Foundation\nlet a = 1\n".write(to: root.appendingPathComponent("App.swift"), atomically: true, encoding: .utf8)
        try "fn main() {}\n".write(to: root.appendingPathComponent("main.rs"), atomically: true, encoding: .utf8)
        try "print(1)\nprint(2)\nprint(3)\n".write(to: root.appendingPathComponent("big.py"), atomically: true, encoding: .utf8)
        try "ignored\n".write(to: ignored.appendingPathComponent("x.py"), atomically: true, encoding: .utf8)

        let report = try FolderAnalyzer.analyze(root: root, maxFiles: 1000, largeLineThreshold: 3)
        #expect(report.totalFiles == 3)
        #expect(report.totalLines == 6)
        #expect(report.languages["Swift"] == 1)
        #expect(report.languages["Rust"] == 1)
        #expect(report.languages["Python"] == 1)
        #expect(report.largeFiles.map(\.relativePath) == ["big.py"])
        #expect(report.toMarkdown().contains("SkyBlitz Swift Folder Scan"))
    }

    @Test func protectsSystemAndPlansSilentEndTask() {
        let table = [
            BackgroundProcRow(pid: 1, parentPid: 0, name: "launchd"),
            BackgroundProcRow(pid: 50, parentPid: 1, name: "SkyBlitz"),
            BackgroundProcRow(pid: 200, parentPid: 1, name: "uTorrent"),
            BackgroundProcRow(pid: 201, parentPid: 200, name: "uTorrentHelper"),
        ]
        let selfBlocked = BackgroundManager.planSilentEndTask(target: "skyblitz", table: table, selfPid: 50)
        #expect(selfBlocked.protectedBlocked)
        #expect(selfBlocked.targetPids.isEmpty)

        let plan = BackgroundManager.planSilentEndTask(target: "uTorrent", table: table, selfPid: 50)
        #expect(!plan.protectedBlocked)
        #expect(plan.targetPids == [200, 201])

        #expect(BackgroundManager.parseCommand("silent end task uTorrent") == .silentEndTask(target: "uTorrent"))
        #expect(BackgroundManager.parseCommand("maximize the Activity Monitor window") == .windowOp(target: "Activity Monitor", op: .maximize))
    }

    @Test func cursorEngineScalesDPIAndTracksDrift() {
        let engine = CursorEngine(CursorEngineConfig(dpiScale: CursorEngine.dpiScale(fromDPI: 192)))
        #expect(abs(engine.effectiveDPIScale - 2.0) < 1e-6)
        #expect(engine.syncOSPosition(CursorPoint(x: 50, y: 50)) == CursorPoint(x: 50, y: 50))
        #expect(engine.syncOSPosition(CursorPoint(x: 52, y: 51)) == CursorPoint(x: 50, y: 50))
        #expect(engine.syncOSPosition(CursorPoint(x: 400, y: 300)) == CursorPoint(x: 400, y: 300))
        #expect(abs(engine.acceleratedDelta(100) - 270.0) < 1e-6)
        let path = engine.smoothPath(from: CursorPoint(x: 0, y: 0), to: CursorPoint(x: 500, y: 0))
        #expect(path.count >= 2 && path.count <= 10)
        #expect(path.last == CursorPoint(x: 500, y: 0))
    }
}
