# Pruebas OWASP de Next Time

Batería de ataques contra un servidor corriendo con la demo (OWASP Top 10 2021 + API Security Top 10).

```bash
cargo run -p nt-server -- --db /tmp/owasp.db --addr 127.0.0.1:47613 --web frontend/dist --demo
python3 tests/owasp/test_owasp.py http://127.0.0.1:47613
```

Usa una base nueva en cada corrida: la prueba de fuerza bruta bloquea correos durante 15 minutos.
Las protecciones principales también están como pruebas de Rust en `crates/nt-core/tests/api.rs`
(`owasp_*`), así que `cargo test` las verifica siempre.
