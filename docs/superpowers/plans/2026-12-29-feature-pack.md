# Feature Pack (6 funcionalidades) — Plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Agregar pack espacial, divisas/commodities ARS, watchlist de países, notificaciones críticas, timeline 48h y i18n EN/ES al dashboard `open-situation-board`.

**Architecture:** Se mantiene el patrón proxy stdlib: `serve.py` agrega 4 endpoints nuevos + extensión de quotes/hotspots con caché `cached()`/`_gdelt_cached()`; `index.html` (archivo único) agrega pestaña, slider, chips, toasts y diccionario i18n. Sin dependencias.

**Tech Stack:** Python 3 stdlib (ThreadingHTTPServer, urllib), HTML/JS vanilla, Leaflet (ya presente).

**Spec:** `docs/superpowers/specs/2026-12-29-feature-pack-design.md`

## Global Constraints

- Solo stdlib Python; cero dependencias pip/npm.
- Repo público: nada de keys; `config.json` sigue gitignoreado; nada personal en commits.
- No romper los 21 endpoints existentes ni las 4 pestañas/capas actuales.
- GDELT: no tocar el gate `gdelt_api_get` (5.5s). Los buckets del timeline leen `_export_agg` (read-only) y descargan slots faltantes con el mismo patrón incremental.
- UI: español por defecto; i18n agrega EN.
- Verificación: NO hay suite pytest (proyecto stdlib puro). Cada tarea verifica con endpoints en vivo (`curl`) y, donde hay UI, navegador (pestaña `http://localhost:8765`, skill browser).
- Servidor: restart con `lsof -ti:8765 | xargs -r kill; cd /home/epoli/Proyectos/test && nohup python3 serve.py 8765 > /tmp/opencode/serve.log 2>&1 &`
- Commits locales por tarea; **push al repo público solo con aprobación explícita del usuario al final**.

## Review Focus

- LL2 sin key limita 15 req/h → TTL 21600s y un solo fetch por render (test: dos llamadas seguidas, la 2ª responde <100ms desde caché).
- DONKI DEMO_KEY es cuota compartida (30/h) → solo 2 requests por ciclo, TTL 900s (test: payload trae FLR o CME o lista vacía sin error).
- OVATION pesa ~930KB → downsample server-side; payload final < 50KB (test: `curl | wc -c`).
- Timeline con `t` arbitrario: timestamps no alineados, fuera de las 48h o slots aún no descargados → nunca 500, degradar a `{"hotspots": []}` (test: `t` de hace 3h, `t` de hace 100h, `t` sin alinear).
- Notificaciones: primer fetch NO notifica histórico (seed silencioso); sin permiso → toast igual (test manual en navegador).
- dolarapi/Yahoo caídos → endpoints devuelven lista vacía con graceful degradation, no 500 (test: forzar parse de respuesta vacía).
- i18n: string sin traducción → fallback ES, nunca `undefined` en pantalla (test: buscar "undefined" en DOM tras toggle EN).

---

### Task 1: Backend Espacio + SpaceNews (lanza, DONKI, aurora, feed)

**Files:**
- Modify: `serve.py` (funciones nuevas + FEEDS + dispatch)

**Interfaces:**
- Produces: `GET /api/launches` → `{"launches":[{name,date,rocket,pad,site,status}],"ts"}`; `GET /api/donki` → `{"events":[{type,date,detail}],"ts"}`; `GET /api/aurora` → `{"forecast_time":str,"cells":[[lon,lat,prob],...]}`; feed `"SpaceNews"` dentro de `/api/news`.

- [ ] **Step 1: Agregar `"SpaceNews": "https://spacenews.com/feed/"` al dict `FEEDS` (línea ~57).**

- [ ] **Step 2: Implementar `launches()` en `serve.py` (cerca de `space()`):**
  `cached("launches", 21600, work)`; work = GET `https://ll.thespacedevs.com/2.2.0/launch/upcoming/?limit=10` (UA browser), mapear `results` → `{"name": r["name"], "date": r["net"], "rocket": r["rocket"]["name"], "pad": r["launch_pad"]["name"], "site": r["launch_site"]["name"], "status": r["status"]["name"]}` con `.get()` defensivos; devolver `{"launches": out, "ts": time.time()}`; ante excepción `{"launches": [], "ts": ..., "error": str(e)[:200]}`.

- [ ] **Step 3: Implementar `donki()` en `serve.py`:**
  `cached("donki", 900, work)`; work = dos GET con `api_key=DEMO_KEY`: `https://api.nasa.gov/DONKI/FLR?start_date=<hace 7 días ISO>` y `.../DONKI/CME?start_date=<ídem>`; mapear FLR → `{"type":"FLR","date":item["beginTime"],"detail":item.get("sourceLocation","")}`; CME → `{"type":"CME","date":item.get("start_time",""),"detail":speed}` donde speed sale de `item["cProfile"][0]["speed"]` si existe; ordenar por fecha desc, top 30; error → `{"events":[], "error":...}`.

- [ ] **Step 4: Implementar `aurora()` en `serve.py`:**
  `cached("aurora", 1800, work)`; work = GET `https://services.swpc.noaa.gov/json/ovation_aurora_latest.json`; el JSON trae `coordinates` = lista de `[lon, lat, prob]` (grilla 1°, 65160 puntos) y claves `"Forecast Time"`; downsample: celda 5° → clave `(int(lon//5), int(lat//5))` guardando prob máx; emitir `{"forecast_time": d.get("Forecast Time",""), "cells": [[lon_c, lat_c, prob], ...]}` con centro de celda `lon_c=kx*5+2.5`, solo `prob>0`; error → `{"cells": [], "error":...}`.

- [ ] **Step 5: Registrar en el dispatch** (bloque `do_GET`, junto a `/api/space`): `/api/launches`, `/api/donki`, `/api/aurora` → `self.send_json(...)`.

- [ ] **Step 6: Restart + verificación en vivo:**
  Restart del servidor; `curl -s localhost:8765/api/launches | python3 -m json.tool | head -20` (debe traer ≥1 lanzamiento) y una 2ª llamada inmediata debe responder <100ms (caché, límite LL2 15/h); ídem `/api/donki` (events ≥0 sin error), `/api/aurora` (cells >0 y `curl -s ... | wc -c` < 50000), `/api/news` (feed "SpaceNews" presente).

- [ ] **Step 7: Commit** `git add serve.py && git commit -m "backend: pack espacio (launches LL2, donki, aurora OVATION) + feed SpaceNews"`

---

### Task 2: Backend divisas/commodities (fx + commodities en quotes)

**Files:**
- Modify: `serve.py` (DEFAULT_SYMBOLS + `fx()` + dispatch)

**Interfaces:**
- Produces: `GET /api/fx` → `{"rates":[{casa,nombre,compra,venta,fecha}],"ts"}`; `/api/quotes` por default incluye ahora `GC=F,CL=F,ZW=F`.

- [ ] **Step 1: Extender `DEFAULT_SYMBOLS` (línea 33) agregando `,GC=F,CL=F,ZW=F`** al final del string existente.

- [ ] **Step 2: Implementar `fx()` en `serve.py`:**
  `cached("fx", 300, work)`; work = GET `https://dolarapi.com/v1/dolares`; filtrar `moneda=="USD"`; mapear → `{"casa":d["casa"],"nombre":d["nombre"],"compra":d.get("compra"),"venta":d.get("venta"),"fecha":(d.get("fechaActualizacion") or "")[:10]}`; devolver `{"rates": out, "ts": time.time()}`; error → `{"rates": [], "error":...}`.

- [ ] **Step 3: Registrar `/api/fx` en el dispatch** (junto a `/api/quotes`).

- [ ] **Step 4: Restart + verificación:** `curl -s localhost:8765/api/fx` (rates con oficial+blue); `curl -s "localhost:8765/api/quotes?symbols=GC=F,CL=F,ZW=F"` (3 precios no null).

- [ ] **Step 5: Commit** `git add serve.py && git commit -m "backend: fx dolarapi (USD ARS) + commodities oro/petróleo/trigo en quotes"`

---

### Task 3: Timeline 48h (backend bucket)

**Files:**
- Modify: `serve.py` (refactor `hotspots()` + dispatch con `t`)

**Interfaces:**
- Consumes: `_export_agg`, `_gdelt_slots`, `_export_fetch`, `_CC_INFO`, `COUNTRY_CENTROIDS` (existentes).
- Produces: `hotspots(t=None)`; `GET /api/hotspots?t=<ISO>` → `{"hotspots":[...],"bucket":ISO}`; sin `t` = comportamiento actual.

- [ ] **Step 1: Refactor extraer helpers de `hotspots().work()`:** `_export_ensure(urls)` (descarga missing con `_export_lock` + poda a 400 más nuevos) y `_export_aggregate(urls)` (suma `agg` por cc → misma lógica de samples/out que hoy). `hotspots()` sin `t` usa ambos con las 192 slots — resultado idéntico al actual.

- [ ] **Step 2: Agregar modo bucket en `hotspots(t=None)`:** si `t` viene: parsear ISO → datetime, alinear a 15 min (`minute - minute%15`); clamp a `[latest_slot_ts - 47h15m, latest_slot_ts]` (latest sale del mismo `lastupdate.txt` que `_gdelt_slots`); urls = 4 slots `ts ∈ {t-45m, t-30m, t-15m, t}` → `GDELT_EXPORT_BASE + fmt + ".export.CSV.zip"`; `_export_ensure(urls)` + `_export_aggregate(urls)`; cache key `"hotspots:b:"+iso` TTL 900 vía `_gdelt_cached`; ante cualquier fallo devolver lista vacía (nunca excepción).

- [ ] **Step 3: Dispatch:** `/api/hotspots` → `t = (q.get("t") or [""])[0]`; `self.send_json({"hotspots": hotspots(t or None), **({"bucket": t} if t else {})})`.

- [ ] **Step 4: Restart + verificación:** `curl -s localhost:8765/api/hotspots` (igual que antes, ≥1 foco); `curl -s "localhost:8765/api/hotspots?t=<hace 3h ISO>"` (200, hotspots lista, bucket presente — puede venir vacía, no es error); `t=<hace 100h>` → 200 con lista vacía; `t=basura` → 200 lista vacía.

- [ ] **Step 5: Commit** `git add serve.py && git commit -m "backend: hotspots por bucket horario (?t=) para timeline 48h"`

---

### Task 4: Frontend — pestaña Espacio + FX/commodities + ticker

**Files:**
- Modify: `index.html` (nav, sección nueva, carga Mundo)

**Interfaces:**
- Consumes: `/api/launches`, `/api/donki`, `/api/aurora`, `/api/fx`, `/api/quotes` (Task 1-2).

- [ ] **Step 1: Botón "🚀 Espacio" en la nav** (mismo patrón que Ciber/Mundo) + sección `<section id="tab-space">` con 3 bloques: `#launchList`, `#donkiList`, `#auroraBox`.

- [ ] **Step 2: `loadSpace()`:** fetch los 3 endpoints; lanzamientos = filas `nombre · cohete · fecha` con countdown (`días/horas` desde `date`); DONKI = filas `type · date · detail`; aurora = `<canvas>` o `<svg>` con círculos por cell (radio ∝ prob, color verde→rojo) sobre fondo oscuro con etiqueta de `forecast_time`; loader/estado vacío por bloque. Llamar en `showTab("space")` (marcar `spaceLoaded`) + auto-refresh cada 15 min mientras la pestaña está visible (mismo patrón que cyber).

- [ ] **Step 3: Ticker:** verificar que el render existente de `/api/quotes` (default symbols) muestra oro/petróleo/trigo sin cambios (los symbols nuevos vienen del server).

- [ ] **Step 4: FX en Mundo:** tarjeta "💱 USD/ARS" junto a gasto militar: fetch `/api/fx` al cargar la pestaña Mundo (marcar flag), filas `casa: compra/venta` + fecha; vacío → "sin datos".

- [ ] **Step 5: Verificación navegador:** abrir pestaña Espacio (lanzar ≥1, donki con eventos, aurora dibujada), Mundo con tarjeta FX, ticker con GC=F. 0 errores de consola.

- [ ] **Step 6: Commit** `git add index.html && git commit -m "frontend: pestaña Espacio (lanzamientos/DONKI/aurora) + tarjeta USD/ARS"`

---

### Task 5: Frontend — watchlist de países

**Files:**
- Modify: `index.html` (header, renderNews, popups hotspots)

**Interfaces:**
- Produce: `localStorage.watchlist` (array de strings), helper `watchHit(text)` (match case-insensitive de algún término).

- [ ] **Step 1: UI header:** input "⭐ países" + chips removibles; persistencia `localStorage.watchlist`; chip "⭐ Mis países" en la cartelera (mismo estilo que los feeds) que filtra items con `watchHit(titulo+descripción)`; sin watchlist el chip no aparece.

- [ ] **Step 2: Hotspots resaltados:** en popup de foco, si `country` matchea algún término → prefijo "⭐ "; markers de países watchlistados con borde blanco (icono con className distinta o `L.circleMarker` overlay).

- [ ] **Step 3: Verificación navegador:** agregar "Ukraine" → chip filtra; quitar → desaparece; recargar página → persiste.

- [ ] **Step 4: Commit** `git add index.html && git commit -m "frontend: watchlist de países (filtro cartelera + resaltado de focos)"`

---

### Task 6: Frontend — timeline 48h

**Files:**
- Modify: `index.html` (slider bajo mapa, render de markers conflictos)

**Interfaces:**
- Consumes: `/api/hotspots?t=` (Task 3).

- [ ] **Step 1: Slider:** bajo el mapa, visible solo con capa conflictos activa: `<input type="range" min="0" max="47">` (posición = horas hacia atrás), etiqueta "hace N h" + botón "48h completo" (posición 48 = modo actual).

- [ ] **Step 2: Cambio de slider:** debounce 400ms → `t = now - N*3600s` ISO → fetch `/api/hotspots?t=` → re-render markers conflictos con `count` del bucket (mismo render que hotspots completo); "48h completo" → fetch sin `t`.

- [ ] **Step 3: Verificación navegador:** activar conflictos, mover slider a hace 3h → markers cambian (pueden ser menos); botón restaura 40 focos; desactivar capa → slider oculto.

- [ ] **Step 4: Commit** `git add index.html && git commit -m "frontend: timeline 48h de focos de conflicto (slider por hora)"`

---

### Task 7: Frontend — notificaciones críticas (always-on)

**Files:**
- Modify: `index.html` (botón header, timers dedicados, toast)

**Interfaces:**
- Produce: `localStorage.seenQuakes`, `localStorage.seenCves` (arrays de ids), `notifyCritical(kind, text)`.

- [ ] **Step 1: Botón "🔔 Avisos" en header:** al click → `Notification.requestPermission()`; estado persistido en `localStorage.alertsOn`; sin permiso, los avisos solo van a toast.

- [ ] **Step 2: Timers dedicados (independientes de capa/pestaña):** `setInterval` 10 min → `/api/quakes` (items con `mag ≥ 6` y `id` no visto → notificar); 20 min → `/api/cves` (`cvss ≥ 9` nuevo → notificar). Primer fetch de cada lista: seed silencioso de ids en `seenQuakes`/`seenCves` sin notificar. Cap de ids guardados: 200 (FIFO).

- [ ] **Step 3: Toast:** contenedor fixed bottom-right; `notifyCritical` muestra toast 8s + `new Notification(...)` si permiso granted. Título ES: "🌍 Sismo M6.5" / "🔓 CVE crítico".

- [ ] **Step 4: Verificación navegador:** activar avisos (permiso), esperar/forzar un fetch con evento M6 simulado en consola (`onquake` test con id nuevo) → toast + notificación; recargar → no repite (dedupe).

- [ ] **Step 5: Commit** `git add index.html && git commit -m "frontend: notificaciones críticas always-on (sismo M6+, CVE CVSS 9+) con toast"`

---

### Task 8: Frontend — i18n EN/ES + README

**Files:**
- Modify: `index.html` (diccionario `I18N`, helper `t()`, botón toggle), `README.md`

**Interfaces:**
- Produce: `I18N = {es:{...}, en:{...}}`, `t(key)` (fallback: ES, luego key), `localStorage.lang` (default "es"), botón "ES|EN" en header.

- [ ] **Step 1: Diccionario:** extraer ~150-200 strings de chrome (títulos de pestañas/secciones, botones, labels de popup estáticos, empty-states, mensajes de error del propio UI). NO traducir datos (titulares, nombres de país del server). `t(k)` devuelve `I18N[lang][k] || I18N.es[k] || k`.

- [ ] **Step 2: Aplicar:** reemplazar strings estáticos por `t('key')`; en templates dinámicos usar `t()` inline; botón "ES|EN" persiste `localStorage.lang` y re-renderiza lo visible.

- [ ] **Step 3: README:** documentar los 4 endpoints nuevos + timeline `?t=` + features en la sección correspondiente (sin keys).

- [ ] **Step 4: Verificación navegador:** toggle EN → chrome en inglés, 0 "undefined" en DOM (`document.body.innerText.includes("undefined")` false), toggle ES → restaura; recarga → idioma persiste.

- [ ] **Step 5: Commit** `git add index.html README.md && git commit -m "frontend: i18n EN/ES con toggle persistido + README de endpoints nuevos"`

---

## Final (fuera de tareas)

- Barrido completo: 25 endpoints en vivo + 0 errores de consola en las 5 pestañas.
- **Push a `origin/main` solo con aprobación explícita del usuario** (repo público).