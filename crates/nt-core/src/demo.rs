//! Jornada de ejemplo (la misma de demo/simulate_day.py) para presentar el sistema.
use crate::db::Db;
use crate::error::R;
use crate::service::{self as S, AgentEvent};
use crate::store;
use chrono::{Duration, NaiveDate};
use serde_json::Value;

const PLANS: &str = include_str!("../demo/plans.json");

fn build(day: &str, tag: &str, plan: &[Value], start: &str) -> (Vec<AgentEvent>, Vec<(String, String, String)>) {
    let mut t = crate::time::parse_ts(&format!("{day}T{start}:00-06:00"));
    let (mut events, mut idles) = (Vec::new(), Vec::new());
    for (n, item) in plan.iter().enumerate() {
        if let Some(m) = item["idle"].as_i64() {
            let end = t + Duration::minutes(m);
            idles.push((format!("{tag}-{day}-idle{n}"), crate::time::iso(&t), crate::time::iso(&end)));
            t = end;
            continue;
        }
        let mut remaining = item["minutes"].as_i64().unwrap_or(0) * 60;
        let mut k = 0;
        while remaining > 0 {
            let chunk = remaining.min(300);
            let end = t + Duration::seconds(chunk);
            let s = |key: &str| item[key].as_str().unwrap_or("").to_string();
            events.push(AgentEvent {
                id: format!("{tag}-{day}-{n}-{k}"),
                start: crate::time::iso(&t),
                end: crate::time::iso(&end),
                process_name: s("process_name"),
                window_title: s("window_title"),
                file_path: s("file_path"),
                url: s("url"),
            });
            t = end;
            remaining -= chunk;
            k += 1;
        }
    }
    (events, idles)
}

/// Carga ayer (confirmado) y hoy (por revisar) para Ana, y hoy para Carlos. Idempotente.
pub fn load_demo_day(db: &mut Db, today: &str) -> R<()> {
    let plans: Value = serde_json::from_str(PLANS)?;
    let yesterday = NaiveDate::parse_from_str(today, "%Y-%m-%d")
        .map(|d| (d - Duration::days(1)).to_string())
        .unwrap_or_else(|_| today.to_string());
    let admin = store::get_user_by_id(db, 3)?.ok_or_else(|| crate::Error::bad("falta el usuario demo"))?;
    // una semana de historial para que el equipo y los reportes tengan qué mostrar
    let mut days: Vec<(i64, String, String, &str, &str)> = vec![
        (1, yesterday.clone(), "ana".into(), "ayer", "09:00"),
        (1, today.to_string(), "ana".into(), "ana", "08:55"),
        (2, today.to_string(), "carlos".into(), "carlos", "09:30"),
    ];
    for back in 1..=6i64 {
        let Ok(d) = NaiveDate::parse_from_str(today, "%Y-%m-%d").map(|d| (d - Duration::days(back)).to_string()) else {
            continue;
        };
        let starts = ["08:40", "09:10", "08:55", "09:25", "08:30", "09:05"];
        if back > 1 {
            let plan = if back % 2 == 0 { "ana" } else { "ayer" };
            days.push((1, d.clone(), format!("ana{back}"), plan, starts[back as usize - 1]));
        }
        let plan = if back % 3 == 0 { "ayer" } else { "carlos" };
        days.push((2, d, format!("carlos{back}"), plan, starts[(back as usize + 2) % 6]));
    }
    for (uid, day, tag, plan, start) in &days {
        let (uid, day, tag, plan, start) = (*uid, day.as_str(), tag.as_str(), *plan, *start);
        let (events, idles) = build(day, tag, plans[plan].as_array().cloned().unwrap_or_default().as_slice(), start);
        S::ingest_events(db, uid, &events)?;
        for (id, s, e) in idles {
            S::ingest_idle(db, uid, &s, &e, &id, "agent")?;
        }
        if day < today {
            S::confirm_day(db, uid, day, &admin, Some(today))?;
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    #[test]
    fn demo_loads() {
        let mut db = crate::open_db(":memory:", true).unwrap();
        super::load_demo_day(&mut db, "2026-12-03").unwrap();
        super::load_demo_day(&mut db, "2026-12-03").unwrap();
        let st = crate::service::day_cut_status(&mut db, 1, "2026-12-03").unwrap();
        assert!(st["totals"]["tracked"].as_i64().unwrap() > 4 * 3600);
        let y = crate::service::day_cut_status(&mut db, 1, "2026-12-02").unwrap();
        assert_eq!(y["totals"]["confirmed"], 150 * 60);
    }
}
