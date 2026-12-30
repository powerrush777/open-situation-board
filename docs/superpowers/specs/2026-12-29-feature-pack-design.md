# Design — Pack de 6 funcionalidades (open-situation-board)

Fecha: 2026-12-29 · Estado: borrador para builder-check

## Intención y por qué

El dashboard público `open-situation-board` (repo GitHub, 100% local, stdlib-only,
datos gratis sin key) necesita crecer en 6 frentes elegidos por el usuario:
pack espacial, divisas/commodities (ARS), watchlist de países, notificaciones
críticas, timeline 48h de focos de conflicto, e i18n EN/ES. El repo es público:
nada de secretos, y la audiencia es internacional (de ahí el i18n).

## Goals

1. Las 6 funcionalidades funcionando en `localhost:8765`, verificadas en navegador.
2. Mantener la filosofía: solo stdlib Python, `index.html` autocontenido, datos
   gratis sin key obligatoria, degradación elegante.
3. Repo público limpio: nada de keys; todo lo nuevo documentado en README.

## Non-goals

- No reescribir el backend ni cambiar el patrón proxy/caché.
- No accounts, sync ni push real-time (solo polling existente).
- No traducir contenido de datos (titulares de noticias quedan en su idioma).

## Anti-goals

- No romper ningún módulo existente (21 endpoints, 4 pestañas, capas).
- No agregar dependencias npm/pip.
- No commitear `config.json` (gitignore) ni keys.

## Constraints

- `serve.py`: ThreadingHTTPServer stdlib; caché `cached(ttl, fn)` stale-while-revalidate.
- GDELT doc API: gate 5.5s (`gdelt_api_get`) — no se toca.
- Browser Notification API: requiere permiso + secure context (localhost ✓).
- LL2: 15 req/h sin key → TTL largo. DONKI: DEMO_KEY (30/h compartido) → TTL medio.
- OVATION: 927KB → downsample server-side.

## Diseño por feature (decisiones del agente; builder puede ajustar)

### 1. 🚀 Pack Espacio
- `serve.py`:
  - `/api/launches`: LL2 `2.2.0/launch/upcoming/?limit=10` → [{name, date, rocket,
    pad, location, status}], TTL 21600s.
  - `/api/donki`: DONKI FLR + CME (`api_key=DEMO_KEY`, start_date=hace 7 días) →
    lista unificada [{type, date, detail}], TTL 900s.
  - `/api/aurora`: OVATION latest → grilla gruesa (celdas ~5°, valor = probabilidad
    máxima) → [[lon, lat, prob]] (lon normalizado a −180..180 en el server), TTL 1800s.
  - SpaceNews RSS (`https://spacenews.com/feed/`) agregado a FEEDS.
- `index.html`: nueva pestaña **🚀 Espacio** (mismo patrón que Ciber/Mundo):
  lista de lanzamientos con countdown, eventos solares, indicador de aurora
  (texto + mini-heatmap de la grilla), y chip "🚀" en la cartelera para SpaceNews.

### 2. 💱 Divisas + commodities
- `serve.py`: extender `/api/quotes` con GC=F (oro), CL=F (petróleo), ZW=F (trigo)
  vía Yahoo ya usado; nuevo `/api/fx` desde `dolarapi.com/v1/dolares` (USD ARS
  oficial + blue) TTL 300s.
- `index.html`: ticker con oro/petróleo/trigo; tarjeta "USD/ARS oficial y blue"
  en la pestaña Mundo (junto a gasto militar).

### 3. 📌 Watchlist de países
- Solo cliente: `localStorage.watchlist` (array de nombres EN como los devuelve
  el servidor). UI: input + chips en el header (junto a lastUpdate).
- Efectos: chip "⭐ Mis países" en cartelera (filtra por término ES/EN usando
  HOTSPOT_KW); focos watchlistados se resaltan (borde blanco + ⭐ en popup).
- `serve.py`: sin cambios.

### 4. 🔔 Notificaciones críticas
- **Always-on (decisión tras builder-check):** timers dedicados que fetchean
  `/api/quakes` cada 10 min y `/api/cves` cada 20 min **sin depender** de la capa
  de sismos ni de la pestaña Ciber (reutilizan la caché del server → cero costo
  upstream, cero cambios en `serve.py`).
- Solo cliente: botón "🔔 Activar avisos" pide permiso Notification.
- Evento nuevo M≥6.0 (id no visto, localStorage `seenQuakes`) → Notification +
  toast en UI. CVE nuevo con CVSS ≥ 9 → ídem (`seenCves`).
- **Seed silencioso** en el primer fetch de cada lista (no notificar histórico).
- Sin permiso: siempre toast visible en la UI (fallback).

### 5. ⏳ Timeline 48h
- `serve.py`: `/api/hotspots?t=<ISO>` → hotspots con counts de la ventana de 1h
  que termina en t (reusa el cache incremental de slots 15-min; TTL 900s por
  bucket). Sin `t` = comportamiento actual (48h completo).
- `index.html`: slider de 48 posiciones bajo el mapa (solo con capa conflictos
  activa); al soltar, fetch del bucket y redibuja markers (tamaño = count del
  bucket); botón "48h completo" restaura.

### 6. 🌐 i18n EN/ES
- `index.html`: diccionario `I18N={es:{…},en:{…}}` + `t(k)`; botón "ES|EN" en el
  header, persistido en localStorage; default ES.
- Se traduce chrome UI: títulos, pestañas, botones, empty-states, labels de
  popups estáticos (~150-200 strings). Datos (titulares, nombres de país del
  servidor) no se traducen; nombres de país usan HOTSPOT_KW (EN→ES) ya existente.
- `serve.py`: mensajes de error mínimos se traducen en cliente o quedan EN.

## Queda a criterio del builder

- Ubicación exacta del panel Espacio (pestaña nueva vs bloque en Mundo).
- UX del slider (debounce, etiqueta de hora, posición inicial).
- Diseño del toast de notificaciones.
- Orden de extracción de strings i18n.
- Buckets del timeline: lectura de `_export_agg` (read-only), solapes de 15-min.

## Decisiones de la revisión (builder-check 2026-12-29)

1. Notificaciones **always-on** (independientes de capa/pestaña) — intent del
   usuario: ser avisado sin estar mirando. Timers dedicados sobre endpoints
   cacheados; seed silencioso del histórico en el primer fetch.
2. Sin cambios en `serve.py` para el feature 4 (la caché ya absorbe el poll).

## Tamaño

Grande: ~200 líneas nuevas en `serve.py` (3 endpoints + quotes/fx extendidos),
~450 en `index.html` (pestaña, slider, watchlist, toasts, i18n). Verificación:
endpoints en vivo + navegador (pestañas, slider, toggle i18n, watchlist).