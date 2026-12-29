# 🌍 Sala de Situación Global (Panel Pentagon)

Dashboard **100% local** (sin claves de API) que reúne en una sola pantalla
conflictos, desastres, clima, datos globales, ciberseguridad, vuelos y mercado.

## Qué incluye

- **📰 Cartelera mundial** — 23 fuentes RSS + **GDELT** (eventos noticiosos
  globales con país/idioma): mundo (BBC Mundo, Clarín, DW, France24, NYT, NPR,
  Al Jazeera), **tecnología/bolsa** (TechCrunch, The Verge, Ars Technica, Hacker
  News, Xataka), **ciberseguridad** (The Hacker News, SecurityWeek,
  BleepingComputer, Krebs, CISA, NIST, Project Zero, Schneier) y **defensa**
  (Naval News, Defense News, Aviation Week).
  Búsqueda, filtro por fuente y chips **💹 Tech/Bolsa**, **🛡️ Ciber**,
  **🪖 Militar** y **🌐 GDELT**.
- **🛡️ Pestaña Ciber** — vulnerabilidades **CVE** más recientes (NVD → GitHub
  Advisories → CIRCL, con fallback), con puntaje CVSS y enlace al reporte.
- **🌍 Pestaña Mundo** — indicadores globales (Banco Mundial + Our World in
  Data): población, esperanza de vida, CO₂ emitido y muertes/año; **💰 gasto
  militar** por país (Banco Mundial: USD y % del PIB); **clima
  espacial** (NOAA SWPC: escalas de radiación/geomagnética + alertas de
  fulguraciones); **estado del mar** (olas en 8 puertos, Open-Meteo Marine);
  más **crímenes y robos** del mes (police.uk, Londres).
- **🗺️ Mapa mundial** (Leaflet + tiles oscuros CARTO, estilo sala de
  operaciones) con capas activables:
  - 🔥 **Focos de conflicto** — **100% dinámicos vía GDELT**: eventos de
    conflicto de las últimas 48h (QuadClass 3/4: verbal y material) colocados en
    el lugar real del evento (ActionGeo) y en el de sus actores — una noticia
    genera un foco por cada lugar mencionado (p. ej. "Trump bombardea Cuba" →
    Cuba **y** EE. UU.); el tamaño del círculo refleja la cantidad de eventos.
    Clic en un foco → la cartelera filtra las noticias relacionadas (el término
    se busca en español e inglés). Si la cartelera RSS no tiene coincidencias
    (p. ej. Finlandia, Polonia, Canadá), el panel busca automáticamente en la
    API de documentos de GDELT (últimos 7 días) y muestra esos titulares. Si
    GDELT no responde, se muestran 17 focos fijos de referencia como fallback.
    Nota: la API de GDELT exige 1 pedido/5s; el servidor serializa las llamadas
    con ese intervalo para nogatillar el rate-limit.
  - ✈️ **Aviones en vuelo** (OpenSky) sobre la zona visible. Con el filtro
    **🎖️ Solo militares** se muestran únicamente aviones militares (heurística
    por callsign: OpenSky no los etiqueta) y se dibujan en naranja.
  - 🌧️ **Radar de tormentas** (RainViewer). Ojo: el radar tiene zoom útil
    ~7 y la cobertura de radar terrestre en Argentina es mínima (~1%), por
    eso lo regional se ve borroso.
  - 📡 **Satélites IR en vivo** (NASA GIBS): 3 satélites geoestacionarios a
    la vez — GOES-19 (Américas), GOES-18 (Pacífico/Alaska) y Himawari-9
    (Asia/Oceanía) — imagen infrarroja real, se actualiza cada ~15 min.
    Entre ellos cubren casi todo el globo (fuera de cada órbita el tile es
    transparente). Europa/África no tiene geoestacionario en GIBS: usá VIIRS.
  - 🌤️ **Color real VIIRS** (NASA GIBS): imagen satelital a color, zoom 9
    (~300 m/píxel), pasadas diurnas del día anterior.
  - 🌎 **Terremotos** (USGS, M2.5+ de las últimas 24 h).
  - 🌋 **Eventos naturales** (NASA EONET): incendios, volcanes, ciclones,
    inundaciones y tormentas de arena activos. Con key gratuita de
    [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov/api) pegada en
    `FIRMS_KEY` (serve.py) se suman los fuegos de detección en casi real.
  - 🛰️ **Estación espacial ISS** (posición en vivo).
  - 🦠 **Ataques cibernéticos** (IPs maliciosas de Feodo C2, Spamhaus DROP,
    ThreatFox y SSLBL, geolocalizadas con ip-api).
  - 🎖️ **Bases militares** (OpenStreetMap/Overpass): bases aéreas, navales y
    cuarteles de la zona visible del mapa, con nombre y tipo.
  - 🚢 **Barcos (AIS)**: posiciones de barcos en todo el mundo vía
    [aisstream.io](https://aisstream.io) (WebSocket). Necesita una **key
    gratuita** pegada en `AIS_KEY` (serve.py); sin key, la capa avisa y el
    resto del dashboard sigue funcionando.
- **📈 Cotizaciones** (Yahoo Finance): acciones, índices (S&P 500, Dow,
  Nasdaq), BTC y EUR/USD, con mini-gráficos y ticker animado.
- **𝕏 Tuits y Bluesky**: widgets de X (@elonmusk, @sama, @paulg) + feeds de
  Bluesky de medios tech.
- **🌤️ Barra de clima** (Open-Meteo) para 8 ciudades del mundo, con badge de
  **calidad del aire** (AQI/PM2.5, Open-Meteo AQ) por ciudad.

## Cómo abrirlo

```bash
git clone https://github.com/TU-USUARIO/NOMBRE-DEL-REPO.git
cd NOMBRE-DEL-REPO
cp config.example.json config.json   # opcional: pegá tu key de CARTO (ver abajo)
python3 serve.py          # puerto 8000 (o: python3 serve.py 8765)
```

Luego abrí **http://localhost:8000** en el navegador.

## 🔑 Keys y configuración (todo opcional)

**El repo no contiene ninguna key ni dato personal.** Las credenciales viven en
archivos locales que `.gitignore` evita que se suban:

| Key       | Dónde va                                                                                       | Para qué                                              |
|-----------|-----------------------------------------------------------|---------------------------------------------|
| **CARTO** | `config.json` (copiá `config.example.json` y pegá la key) | Tiles del mapa oscuro (sin key, el mapa igual funciona con límite de uso) |
| **AIS**   | `AIS_KEY` en `serve.py` (gratis en [aisstream.io](https://aisstream.io))                       | Capa 🚢 barcos                                   |
| **FIRMS** | `FIRMS_KEY` en `serve.py` (gratis en [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov/api))   | Fuegos 🔥 casi reales (NASA EONET)                |

La key de CARTO es gratuita creándote cuenta en [carto.com](https://carto.com)
(Basemaps → free). `index.html` la lee de `config.json` al arrancar; si el
archivo no existe, el mapa usa los tiles sin key (funcionan con límite de uso).

> `serve.py` usa solo la librería estándar de Python 3 (no hay que instalar
> nada). Hace de proxy entre el navegador y las APIs (evita CORS) y cachea las
> respuestas (noticias 2 min, CVEs 15 min, ataques/indicadores 1 h, etc.) con
> *stale-while-revalidate*: si la caché expira, responde al instante con el dato
> viejo y lo refresca en un hilo de fondo — nunca bloquea con datos viejos.

Si abrís `index.html` directamente (doble clic), funciona en *modo limitado*:
noticias (vía rss2json) y radar. CVEs, ataques, indicadores, crímenes,
cotizaciones y vuelos requieren el servidor.

## Actualización automática

Con la página abierta, todo se refresca solo: noticias 5 min, cotizaciones y
vuelos 1 min, radar/terremotos 10 min, satélites IR/ataques/eventos naturales
15 min, clima 30 min, y las pestañas **🌍 Mundo** y **🛡️ Ciber** cada 20 min
(solo si ya las abriste). Cada sección tiene además su botón **⟳** manual.
La frescura real la fija la caché del servidor (mínimo entre ambos).

## Archivos

| Archivo                | Rol                                          |
|------------------------|----------------------------------------------|
| `index.html`           | Toda la interfaz (HTML/CSS/JS en un archivo) |
| `serve.py`             | Servidor estático + proxy de APIs            |
| `config.example.json`  | Plantilla de keys → copiá a `config.json`    |

## Fuentes

Noticias: RSS de cada medio + GDELT · Focos de conflicto: GDELT export CSV
(48h, lugar real del evento + actores) · Defensa: Naval News / Defense News /
Aviation Week · CVE: NVD / GitHub Advisories / CIRCL ·
Ataques: abuse.ch (Feodo, SSLBL, ThreatFox) + Spamhaus DROP ·
Bases: OpenStreetMap/Overpass · Barcos: AIS (aisstream.io) ·
Gasto militar: Banco Mundial ·
Indicadores: Banco Mundial + Our World in Data · Crímenes: police.uk ·
Vuelos: OpenSky · Sismos: USGS · ISS: WhereTheISS · Radar: RainViewer ·
Eventos naturales: NASA EONET/FIRMS · Aire/Mar: Open-Meteo ·
Espacio: NOAA SWPC · Clima: Open-Meteo · Cotizaciones: Yahoo Finance ·
Mapa: CARTO/OpenStreetMap.