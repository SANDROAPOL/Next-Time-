//! Fechas y horas en formato ISO-8601 con zona (igual que `datetime.isoformat()` de Python).
use chrono::{DateTime, FixedOffset, Local, NaiveDateTime, TimeZone};

/// Interpreta `2026-12-03T09:00:00-06:00`; si no trae zona se asume la hora local.
pub fn parse_ts(s: &str) -> DateTime<FixedOffset> {
    let s = s.trim();
    if let Ok(d) = DateTime::parse_from_rfc3339(s) {
        return d;
    }
    for fmt in ["%Y-%m-%dT%H:%M:%S%.f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M"] {
        if let Ok(n) = NaiveDateTime::parse_from_str(s, fmt) {
            if let Some(d) = Local.from_local_datetime(&n).earliest() {
                return d.fixed_offset();
            }
        }
    }
    DateTime::from_timestamp(0, 0).unwrap().fixed_offset()
}

/// Segundos entre dos marcas (redondeado como en Python).
pub fn seconds_between(start: &str, end: &str) -> i64 {
    let ms = (parse_ts(end) - parse_ts(start)).num_milliseconds();
    (ms as f64 / 1000.0).round() as i64
}

/// Marca con precisión de segundos: `2026-12-03T09:00:00-06:00`.
pub fn iso(d: &DateTime<FixedOffset>) -> String {
    d.format("%Y-%m-%dT%H:%M:%S%:z").to_string()
}

pub fn now_local() -> DateTime<FixedOffset> {
    Local::now().fixed_offset()
}

pub fn today() -> String {
    Local::now().date_naive().to_string()
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn parses() {
        assert_eq!(seconds_between("2026-12-03T09:00:00-06:00", "2026-12-03T09:10:00-06:00"), 600);
        assert_eq!(iso(&parse_ts("2026-12-03T09:00:00-06:00")), "2026-12-03T09:00:00-06:00");
        assert_eq!(iso(&parse_ts("2026-12-03T15:00:00+00:00")), "2026-12-03T15:00:00+00:00");
    }
}
