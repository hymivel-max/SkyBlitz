import Foundation

/// Zero-latency cursor acceleration, DPI auto-scaling, and OS pointer drift
/// synchronization for SkyBlitz's Swift core.
public struct CursorPoint: Equatable, Sendable {
    public let x: Double
    public let y: Double

    public init(x: Double, y: Double) {
        self.x = x
        self.y = y
    }
}

public struct CursorEngineConfig: Equatable, Sendable {
    public var autoDPI: Bool
    public var dpiScale: Double
    public var acceleration: Double
    public var doubleClickGapMs: Int
    public var smoothDurationMs: Int
    public var driftThresholdPx: Double

    public init(
        autoDPI: Bool = true,
        dpiScale: Double = 1.0,
        acceleration: Double = 1.35,
        doubleClickGapMs: Int = 15,
        smoothDurationMs: Int = 42,
        driftThresholdPx: Double = 4.0
    ) {
        self.autoDPI = autoDPI
        self.dpiScale = dpiScale
        self.acceleration = acceleration
        self.doubleClickGapMs = doubleClickGapMs
        self.smoothDurationMs = smoothDurationMs
        self.driftThresholdPx = driftThresholdPx
    }
}

public final class CursorEngine: @unchecked Sendable {
    public var config: CursorEngineConfig
    private var trackedPosition: CursorPoint?

    public init(config: CursorEngineConfig = CursorEngineConfig()) {
        self.config = config
    }

    public static func dpiScale(fromDPI dpi: Int) -> Double {
        guard dpi >= 96 else { return 1.0 }
        return min(4.0, max(1.0, Double(dpi) / 96.0))
    }

    public var effectiveDPIScale: Double {
        guard config.autoDPI else { return 1.0 }
        return min(4.0, max(1.0, config.dpiScale))
    }

    @discardableResult
    public func syncOSPosition(_ osPoint: CursorPoint) -> CursorPoint {
        guard let cur = trackedPosition else {
            trackedPosition = osPoint
            return osPoint
        }
        let dist = hypot(osPoint.x - cur.x, osPoint.y - cur.y)
        if dist > config.driftThresholdPx {
            trackedPosition = osPoint
            return osPoint
        }
        return cur
    }

    public func acceleratedDelta(_ delta: Double) -> Double {
        let accel = abs(delta) >= 60.0 ? min(4.0, max(0.5, config.acceleration)) : 1.0
        return delta * effectiveDPIScale * accel
    }

    public func smoothPath(from: CursorPoint, to: CursorPoint) -> [CursorPoint] {
        let dist = hypot(to.x - from.x, to.y - from.y)
        guard dist > 2.0 else { return [to] }
        let stepUnit = 55.0 * effectiveDPIScale
        let steps = min(10, max(2, Int(dist / stepUnit)))
        return (1...steps).map { i in
            let u = Double(i) / Double(steps)
            let eased = u * u * (3.0 - 2.0 * u)
            return CursorPoint(
                x: from.x + (to.x - from.x) * eased,
                y: from.y + (to.y - from.y) * eased
            )
        }
    }
}
