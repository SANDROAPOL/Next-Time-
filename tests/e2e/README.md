# Pruebas de extremo a extremo

```bash
cargo run --release -p nt-server -- --db /tmp/e2e.db --addr 127.0.0.1:47614 --web frontend/dist --demo
python3 tests/e2e/test_funcional.py http://127.0.0.1:47614   # 48 pruebas: un día de trabajo con los 3 roles
python3 tests/e2e/test_pantallas.py http://127.0.0.1:47614   # cada pantalla, cada rol, en computadora y celular (Playwright)
```

Usa una base nueva en cada corrida (`rm /tmp/e2e.db*`).
