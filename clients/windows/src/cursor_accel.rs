//! Native zero-latency cursor acceleration, DPI scaling, and live OS drift
//! synchronization for SkyBlitz's Windows client.

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct CursorPoint {
    pub x: f64,
    pub y: f64,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct CursorConfig {
    pub auto_dpi: bool,
    pub dpi_scale: f64,
    pub acceleration: f64,
    pub double_click_gap_ms: u64,
    pub smooth_duration_ms: u64,
    pub drift_threshold_px: f64,
}

impl Default for CursorConfig {
    fn default() -> Self {
        Self {
            auto_dpi: true,
            dpi_scale: 1.0,
            acceleration: 1.35,
            double_click_gap_ms: 15,
            smooth_duration_ms: 42,
            drift_threshold_px: 4.0,
        }
    }
}

#[derive(Debug, Clone)]
pub struct CursorTracker {
    cfg: CursorConfig,
    pos: Option<CursorPoint>,
}

impl CursorTracker {
    pub fn new(cfg: CursorConfig) -> Self {
        Self { cfg, pos: None }
    }

    pub fn dpi_scale_from_dpi(dpi: u32) -> f64 {
        if dpi < 96 {
            1.0
        } else {
            (dpi as f64 / 96.0).clamp(1.0, 4.0)
        }
    }

    pub fn set_dpi(&mut self, dpi: u32) {
        self.cfg.dpi_scale = Self::dpi_scale_from_dpi(dpi);
    }

    pub fn effective_dpi_scale(&self) -> f64 {
        if self.cfg.auto_dpi {
            self.cfg.dpi_scale.clamp(1.0, 4.0)
        } else {
            1.0
        }
    }

    /// Reconcile cached pointer position with live OS cursor drift (> threshold).
    pub fn sync_os_position(&mut self, os_pos: CursorPoint) -> CursorPoint {
        match self.pos {
            None => {
                self.pos = Some(os_pos);
                os_pos
            }
            Some(cur) => {
                let dist = (os_pos.x - cur.x).hypot(os_pos.y - cur.y);
                if dist > self.cfg.drift_threshold_px {
                    self.pos = Some(os_pos);
                    os_pos
                } else {
                    cur
                }
            }
        }
    }

    pub fn accelerated_delta(&self, delta: f64) -> f64 {
        let scale = self.effective_dpi_scale();
        let accel = if delta.abs() >= 60.0 {
            self.cfg.acceleration.clamp(0.5, 4.0)
        } else {
            1.0
        };
        delta * scale * accel
    }

    /// Generate rapid smoothstep intermediate coordinates for zero-lag glide.
    pub fn smooth_path(&self, from: CursorPoint, to: CursorPoint) -> Vec<CursorPoint> {
        let dist = (to.x - from.x).hypot(to.y - from.y);
        if dist <= 2.0 {
            return vec![to];
        }
        let step_unit = 55.0 * self.effective_dpi_scale();
        let steps = ((dist / step_unit) as usize).clamp(2, 10);
        let mut out = Vec::with_capacity(steps);
        for i in 1..=steps {
            let u = i as f64 / steps as f64;
            let eased = u * u * (3.0 - 2.0 * u);
            out.push(CursorPoint {
                x: from.x + (to.x - from.x) * eased,
                y: from.y + (to.y - from.y) * eased,
            });
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scales_dpi_and_tracks_external_drift() {
        let mut tracker = CursorTracker::new(CursorConfig::default());
        tracker.set_dpi(144);
        assert!((tracker.effective_dpi_scale() - 1.5).abs() < 1e-6);

        let p0 = tracker.sync_os_position(CursorPoint { x: 100.0, y: 100.0 });
        assert_eq!(p0, CursorPoint { x: 100.0, y: 100.0 });
        // Sub-threshold jitter keeps existing anchor
        assert_eq!(
            tracker.sync_os_position(CursorPoint { x: 102.0, y: 101.0 }),
            CursorPoint { x: 100.0, y: 100.0 }
        );
        // Rapid external cursor jump syncs immediately
        assert_eq!(
            tracker.sync_os_position(CursorPoint { x: 640.0, y: 420.0 }),
            CursorPoint { x: 640.0, y: 420.0 }
        );
    }

    #[test]
    fn applies_acceleration_and_builds_bounded_smooth_path() {
        let mut tracker = CursorTracker::new(CursorConfig::default());
        tracker.set_dpi(192); // 2.0x
        let d_small = tracker.accelerated_delta(20.0);
        let d_large = tracker.accelerated_delta(100.0);
        assert!((d_small - 40.0).abs() < 1e-6);
        assert!((d_large - 270.0).abs() < 1e-6);

        let path = tracker.smooth_path(CursorPoint { x: 0.0, y: 0.0 }, CursorPoint { x: 500.0, y: 0.0 });
        assert!(path.len() >= 2 && path.len() <= 10);
        assert_eq!(path.last().copied(), Some(CursorPoint { x: 500.0, y: 0.0 }));
    }
}
