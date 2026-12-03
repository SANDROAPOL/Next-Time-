# Tempo frontend

SPA de React + TypeScript + Vite. React Router gestiona las pantallas, Zustand conserva
preferencias globales, y `apiRequest` centraliza las llamadas HTTP y los errores visibles.
La interfaz usa variables CSS para el sistema Glass UI y Framer Motion para transiciones sutiles.

## Desarrollo

```powershell
npm.cmd install
Copy-Item .env.example .env
npm.cmd run dev
```

Vite proxya `/api` al FastAPI local configurado en `VITE_API_PROXY_TARGET`. Cambia
`VITE_API_BASE_URL` si el frontend debe consumir otra URL.

## Scripts

- `npm.cmd run dev`: servidor de desarrollo.
- `npm.cmd run build`: verificación TypeScript y bundle de producción.
- `npm.cmd run lint`: análisis estático.
- `npm.cmd run preview`: previsualiza `dist`.

La Fase 1 entrega el sistema visual, layout, rutas y base HTTP. El build se escribe en
`../web/spa`, que el backend existente ya sirve en `/static/spa/`; el panel WebView abre
`/static/spa/index.html`. Se usa `HashRouter` para que las rutas funcionen bajo ese subpath
sin cambiar FastAPI ni reemplazar la página actual en `/`.

Los contratos concretos para proyectos, tareas, sesiones y reportes se conectarán en sus fases
correspondientes.
