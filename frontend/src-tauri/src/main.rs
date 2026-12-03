// Sin consola en Windows (también en desarrollo no molesta).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    next_time_lib::run()
}
