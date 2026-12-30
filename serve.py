#!/usr/bin/env python3
"""
Panel Global — servidor local (solo librería estándar de Python 3).
Sirve index.html y hace de proxy para las APIs (noticias, cotizaciones, vuelos, radar).

Uso:  python3 serve.py [puerto]     (por defecto 8000)
Luego abrí:  http://localhost:8000
"""
import csv
import datetime
import functools
import io
import json
import os
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
os.chdir(os.path.dirname(os.path.abspath(__file__)))

UA = {"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")}

DEFAULT_SYMBOLS = "AAPL,MSFT,GOOGL,AMZN,NVDA,META,TSLA,AMD,NFLX,JPM,V,BTC-USD,EURUSD=X,^GSPC,^DJI,^IXIC,GC=F,CL=F,ZW=F"

FEEDS = {
    "BBC Mundo":   "https://feeds.bbci.co.uk/mundo/rss.xml",
    "Clarín":      "https://www.clarin.com/rss/lo-ultimo/",
    "DW Español":  "https://rss.dw.com/xml/rss-sp-all",
    "France24":    "https://www.france24.com/es/rss",
    "NYT World":   "https://rss.nytimes.com/services/xml/rss/nyt/World.xml",
    "NPR World":   "https://feeds.npr.org/1004/rss.xml",
    "Al Jazeera":  "https://www.aljazeera.com/xml/rss/all.xml",
    "TechCrunch":  "https://techcrunch.com/feed/",
    "The Verge":   "https://www.theverge.com/rss/index.xml",
    "Ars Technica":"https://feeds.arstechnica.com/arstechnica/index",
    "Hacker News": "https://hnrss.org/frontpage",
    "Xataka":      "https://www.xataka.com/index.xml",
    "The Hacker News": "https://feeds.feedburner.com/TheHackersNews",
    "SecurityWeek":    "https://securityweek.com/feed",
    "BleepingComputer":"https://www.bleepingcomputer.com/feed/",
    "Krebs on Security":"https://krebsonsecurity.com/feed/",
    "CISA":            "https://www.cisa.gov/rss.xml",
    "NIST":            "https://www.nist.gov/news-events/news/rss.xml",
    "Project Zero":    "https://googleprojectzero.blogspot.com/feeds/posts/default",
    "Schneier":        "https://www.schneier.com/feed/atom/",
    "Naval News":      "https://navalnews.com/feed",
    "Defense News":    "https://www.defensenews.com/arc/outboundfeeds/rss",
    "Aviation Week":   "https://aviationweek.com/rss.xml",
    "SpaceNews":       "https://spacenews.com/feed/",
}

# ---------------- caché simple ----------------
_cache = {}
_lock = threading.Lock()
_refreshing = set()

def cached(key, ttl, fn):
    """Cache con stale-while-revalidate: si expira, devuelve lo viejo ya
    y refresca en un hilo de fondo (nunca bloquea con datos viejos)."""
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] > time.time():
            return hit[1]
        stale = hit[1] if hit else None
        if hit is not None and key not in _refreshing:
            _refreshing.add(key)
            def bg():
                try:
                    val = fn()
                    with _lock:
                        _cache[key] = (time.time() + ttl, val)
                except Exception:
                    pass
                finally:
                    with _lock:
                        _refreshing.discard(key)
            threading.Thread(target=bg, daemon=True).start()
            return stale
    val = fn()
    with _lock:
        _cache[key] = (time.time() + ttl, val)
    return val

def get(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

# La doc API de GDELT exige 1 pedido/5s por IP y reinicia el castigo con cada
# violación (el castigo real dura minutos). Se serializan todas las llamadas
# con un intervalo mínimo para que nunca se pisen entre sí.
_gdelt_api_lock = threading.Lock()
_gdelt_api_next = [0.0]

def gdelt_api_get(url, timeout=20):
    with _gdelt_api_lock:
        slot = max(time.time(), _gdelt_api_next[0])   # reserva un slot ≥5.5s
        _gdelt_api_next[0] = slot + 5.5
        delay = slot - time.time()
        if delay > 0:
            time.sleep(delay)
        return get(url, timeout)

# ---------------- noticias ----------------
def strip_html(s):
    s = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", s or "", flags=re.S)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip()

ATOM = "{http://www.w3.org/2005/Atom}"

def fetch_feed(name, url):
    def work():
        try:
            root = ET.fromstring(get(url, 30))
            is_atom = root.tag == ATOM + "feed"
            entries = root.findall(ATOM + "entry") if is_atom else list(root.iter("item"))
            items = []
            for it in entries:
                if is_atom:
                    title = (it.findtext(ATOM + "title") or "").strip()
                    link = ""
                    for l in it.findall(ATOM + "link"):
                        if (l.get("rel") in (None, "alternate")) and l.get("href"):
                            link = l.get("href")
                            break
                    date = it.findtext(ATOM + "updated") or it.findtext(ATOM + "published") or ""
                    desc = it.findtext(ATOM + "summary") or it.findtext(ATOM + "content") or ""
                else:
                    title = (it.findtext("title") or "").strip()
                    link = (it.findtext("link") or "").strip()
                    date = it.findtext("pubDate") or it.findtext("{http://purl.org/dc/elements/1.1/}date") or ""
                    desc = it.findtext("description") or ""
                if not title:
                    continue
                try:
                    ts = parsedate_to_datetime(date).isoformat()
                except Exception:
                    ts = date.strip() or None
                items.append({
                    "feed": name,
                    "title": title,
                    "link": link,
                    "date": ts,
                    "desc": strip_html(desc)[:280],
                })
                if len(items) >= 20:
                    break
            return {"feed": name, "items": items}
        except Exception as e:
            return {"feed": name, "items": [], "error": str(e)[:200]}
    return cached("feed:" + name, 120, work)

# ---------------- cotizaciones (Yahoo) ----------------
def quotes(symbols):
    def work():
        def one(sym):
            last_err = "sin datos"
            for host in ("query1", "query2"):
                try:
                    u = ("https://%s.finance.yahoo.com/v8/finance/chart/%s?range=1mo&interval=1d"
                         % (host, urllib.parse.quote(sym)))
                    data = json.loads(get(u, 20))
                    res = data["chart"]["result"][0]
                    meta = res.get("meta", {}) or {}
                    closes = (res.get("indicators", {}).get("quote", [{}])[0].get("close") or [])
                    closes = [round(c, 2) for c in closes if c is not None]
                    return {
                        "symbol": sym,
                        "name": meta.get("longName") or sym,
                        "price": meta.get("regularMarketPrice"),
                        "prev": meta.get("chartPreviousClose"),
                        "currency": meta.get("currency") or "",
                        "exchange": meta.get("exchangeName") or "",
                        "closes": closes[-40:],
                    }
                except Exception as e:
                    last_err = str(e)[:120]
                    time.sleep(0.5)
            return {"symbol": sym, "error": last_err}
        with ThreadPoolExecutor(4) as ex:
            return list(ex.map(one, symbols))
    return cached("quotes:" + ",".join(symbols), 60, work)

# ---------------- divisas ARS (dolarapi) ----------------
def fx():
    def work():
        try:
            data = json.loads(get("https://dolarapi.com/v1/dolares", 25))
            out = [{"casa": d["casa"], "nombre": d["nombre"],
                    "compra": d.get("compra"), "venta": d.get("venta"),
                    "fecha": (d.get("fechaActualizacion") or "")[:10]}
                   for d in data if d.get("moneda") == "USD"]
            return {"rates": out, "ts": time.time()}
        except Exception as e:
            return {"rates": [], "error": str(e)[:200]}
    return cached("fx", 300, work)

# ---------------- vuelos (OpenSky) ----------------
def flights(lamin, lamax, lonmin, lonmax):
    def work():
        try:
            data = json.loads(get("https://opensky-network.org/api/states/all", 60))
            states = data.get("states") or []
            out = []
            for s in states:
                lon, lat = s[5], s[6]
                if lon is None or lat is None:
                    continue
                if lamin is not None and not (lamin <= lat <= lamax and lonmin <= lon <= lonmax):
                    continue
                out.append({
                    "c": (s[1] or "").strip() or s[0],
                    "k": s[2] or "",
                    "lat": round(lat, 3),
                    "lon": round(lon, 3),
                    "alt": round(s[13] or 0),
                    "vel": round(s[9] or 0),
                    "trk": round(s[10] or 0),
                    "g": bool(s[8]),
                })
            return {"states": out[:1500], "total": len(out), "ts": data.get("time")}
        except Exception as e:
            return {"states": [], "error": str(e)[:200]}
    return cached("flights:%s,%s,%s,%s" % (lamin, lamax, lonmin, lonmax), 45, work)

# ---------------- bluesky ----------------
BSKY_HANDLES = ["techcrunch.com", "linusmediagroup.com", "arstechnica.com"]

def bsky(handles):
    def work():
        def one(h):
            try:
                data = json.loads(get(
                    "https://api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed?actor=%s&limit=8"
                    % urllib.parse.quote(h), 20))
                posts = []
                for p in data.get("feed", []):
                    r = p.get("post", {}) or {}
                    rec = r.get("record", {}) or {}
                    text = (rec.get("text") or "").strip()
                    if not text:
                        continue
                    posts.append({
                        "text": text[:400],
                        "created": rec.get("createdAt") or "",
                        "likes": r.get("likeCount") or 0,
                        "reposts": r.get("repostCount") or 0,
                        "rkey": (r.get("uri") or "").rsplit("/", 1)[-1],
                    })
                return {"handle": h, "posts": posts[:8]}
            except Exception as e:
                return {"handle": h, "posts": [], "error": str(e)[:150]}
        with ThreadPoolExecutor(3) as ex:
            return list(ex.map(one, handles))
    return cached("bsky:" + ",".join(handles), 300, work)

# ---------------- sismos (USGS) ----------------
def quakes():
    def work():
        try:
            data = json.loads(get(
                "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_day.geojson", 25))
            out = []
            for f in data.get("features", []):
                p = f.get("properties", {}) or {}
                c = (f.get("geometry", {}) or {}).get("coordinates") or []
                if len(c) < 3:
                    continue
                out.append({
                    "lat": round(c[1], 3), "lon": round(c[0], 3),
                    "depth": round(c[2], 1),
                    "mag": p.get("mag"), "place": p.get("place") or "",
                    "time": p.get("time"), "tsunami": bool(p.get("tsunami")),
                    "url": p.get("url") or "",
                })
            return {"quakes": out, "count": len(out)}
        except Exception as e:
            return {"quakes": [], "error": str(e)[:200]}
    return cached("quakes", 600, work)

# ---------------- ISS ----------------
def iss():
    def work():
        try:
            d = json.loads(get("https://api.wheretheiss.at/v1/satellites/25544", 15))
            return {"lat": d["latitude"], "lon": d["longitude"],
                    "alt": round(d.get("altitude") or 0),
                    "vel": round((d.get("velocity") or 0) * 3.6),
                    "visibility": d.get("visibility") or ""}
        except Exception as e:
            return {"error": str(e)[:150]}
    return cached("iss", 10, work)

# ---------------- clima (Open-Meteo) ----------------
CITIES = [
    ("Buenos Aires", -34.61, -58.38),
    ("São Paulo",    -23.55, -46.63),
    ("Ciudad de México", 19.43, -99.13),
    ("Madrid",       40.42, -3.70),
    ("Nueva York",   40.71, -74.01),
    ("Londres",      51.51, -0.13),
    ("París",        48.86, 2.35),
    ("Tokio",        35.68, 139.69),
]

def weather():
    def work():
        def one(c):
            name, lat, lon = c
            out = {"name": name}
            try:
                d = json.loads(get(
                    "https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s"
                    "&current=temperature_2m,weather_code,wind_speed_10m" % (lat, lon), 20))
                cur = d.get("current", {}) or {}
                out.update({"temp": cur.get("temperature_2m"),
                            "code": cur.get("weather_code"), "wind": cur.get("wind_speed_10m")})
            except Exception:
                return {"name": name, "error": True}
            try:  # calidad del aire (Open-Meteo AQ)
                d2 = json.loads(get(
                    "https://air-quality-api.open-meteo.com/v1/air-quality?latitude=%s&longitude=%s"
                    "&current=us_aqi,pm2_5" % (lat, lon), 20))
                cur2 = d2.get("current", {}) or {}
                out["aqi"] = cur2.get("us_aqi")
                out["pm25"] = cur2.get("pm2_5")
            except Exception:
                pass
            return out
        with ThreadPoolExecutor(8) as ex:
            return list(ex.map(one, CITIES))
    return cached("weather", 1800, work)

# ---------------- estado del mar (Open-Meteo Marine) ----------------
PORTS = [
    ("Buenos Aires", -34.61, -58.38),
    ("Santos",       -23.96, -46.33),
    ("Rotterdam",    51.95, 4.14),
    ("Hamburg",      53.55, 9.99),
    ("Singapur",     1.26, 103.82),
    ("Shanghái",     31.23, 121.49),
    ("Nueva York",   40.65, -74.05),
    ("Cidade do Cabo", -33.92, 18.44),
]

def marine():
    def work():
        def one(p):
            name, lat, lon = p
            try:
                d = json.loads(get(
                    "https://marine-api.open-meteo.com/v1/marine?latitude=%s&longitude=%s"
                    "&current=wave_height,wave_direction,wave_period" % (lat, lon), 20))
                cur = d.get("current", {}) or {}
                return {"name": name, "wave": cur.get("wave_height"),
                        "dir": cur.get("wave_direction"), "period": cur.get("wave_period")}
            except Exception:
                return {"name": name, "error": True}
        with ThreadPoolExecutor(8) as ex:
            return list(ex.map(one, PORTS))
    return cached("marine", 3600, work)

# ---------------- clima espacial (NOAA SWPC) ----------------
def space():
    def work():
        alerts = []
        try:
            d = json.loads(get("https://services.swpc.noaa.gov/products/alerts.json", 25))
            for a in d if isinstance(d, list) else []:
                alerts.append({
                    "product": a.get("product_id") or "",
                    "time": (a.get("issue_datetime") or "")[:16],
                    "message": (a.get("message") or "")[:350],
                })
        except Exception:
            pass
        scales = {}
        try:
            d = json.loads(get("https://services.swpc.noaa.gov/products/noaa-scales.json", 20))
            for k, v in (d or {}).items():
                entry = {}
                for kk, label in (("R", "Radio"), ("S", "Radiación solar"), ("G", "Geomagnética")):
                    s = (v.get(kk) or {})
                    entry[label] = {"scale": s.get("Scale"), "text": s.get("Text") or ""}
                entry["stamp"] = (v.get("DateStamp") or "") + " " + (v.get("TimeStamp") or "")
                scales[k] = entry
        except Exception:
            pass
        return {"alerts": alerts[:30], "scales": scales}
    return cached("space", 600, work)

# ---------------- lanzamientos espaciales (LL2, anónimo 15 req/h) ----------------
def launches():
    def work():
        try:
            d = json.loads(get("https://ll.thespacedevs.com/2.2.0/launch/upcoming/?limit=10", 25))
            out = []
            for r in d.get("results", []) or []:
                pad = r.get("pad") or {}
                rocket = (r.get("rocket") or {}).get("configuration") or {}
                out.append({
                    "name": r.get("name") or "",
                    "date": r.get("net") or "",
                    "rocket": rocket.get("full_name") or rocket.get("name") or "",
                    "pad": pad.get("name") or "",
                    "site": (pad.get("location") or {}).get("name") or "",
                    "status": (r.get("status") or {}).get("name") or "",
                })
            return {"launches": out, "ts": time.time()}
        except Exception as e:
            return {"launches": [], "ts": time.time(), "error": str(e)[:200]}
    return cached("launches", 21600, work)

# ---------------- actividad solar (NASA DONKI) ----------------
# Desde 2026-09-30 el API DONKI vive en CCMC (ccmc.gsfc.nasa.gov/DONKI-API/get/*,
# sin key y sin slash final); la ruta vieja api.nasa.gov/DONKI/FLR da 404.
def donki():
    def work():
        start = (datetime.datetime.utcnow() - datetime.timedelta(days=7)).strftime("%Y-%m-%d")
        events = []
        err = None
        try:
            for kind in ("FLR", "CME"):
                d = json.loads(get(
                    "https://ccmc.gsfc.nasa.gov/DONKI-API/get/%s?startDate=%s" % (kind, start), 25))
                for item in d if isinstance(d, list) else []:
                    if kind == "FLR":
                        events.append({"type": "FLR", "date": item.get("beginTime") or "",
                                       "detail": item.get("sourceLocation") or ""})
                    else:
                        speed = ""
                        analyses = item.get("cmeAnalyses") or []
                        if analyses and isinstance(analyses[0], dict):
                            speed = str(analyses[0].get("speed") or "")
                        events.append({"type": "CME", "date": item.get("startTime") or "",
                                       "detail": speed})
        except Exception as e:
            err = str(e)[:200]
        events.sort(key=lambda x: x["date"], reverse=True)
        out = {"events": events[:30], "ts": time.time()}
        if err:
            out["error"] = err
        return out
    return cached("donki", 900, work)

# ---------------- aurora OVATION (downsample 5°, solo prob > 0) ----------------
# Contrato: cells = [[lon, lat, prob]] con lon NORMALIZADO a −180..180 (el
# server es la autoridad). OVATION viene en 0..360; sin normalizar, las celdas
# lon>180 se proyectan fuera del canvas (x=(lon+180)/360*w del frontend) y se
# pierden Américas/Alaska/Pacífico.
def aurora():
    def work():
        try:
            d = json.loads(get("https://services.swpc.noaa.gov/json/ovation_aurora_latest.json", 30))
            cells = {}
            for lon, lat, prob in (d.get("coordinates") or []):
                try:
                    lon, lat, prob = float(lon), float(lat), float(prob)
                except Exception:
                    continue
                if prob <= 0:
                    continue
                key = (int(lon // 5), int(lat // 5))
                if prob > cells.get(key, 0):
                    cells[key] = prob
            out = []
            for (kx, ky), p in cells.items():
                lon_c = kx * 5 + 2.5
                if lon_c > 180:
                    lon_c -= 360          # 0..360 → −180..180 (misma celda 5°)
                out.append([lon_c, ky * 5 + 2.5, p])
            return {"forecast_time": d.get("Forecast Time", ""), "cells": out}
        except Exception as e:
            return {"cells": [], "error": str(e)[:200]}
    return cached("aurora", 1800, work)

# ---------------- eventos naturales (EONET + FIRMS opcional) ----------------
FIRMS_KEY = ""  # key gratis en https://firms.modaps.eosdis.nasa.gov/api (vacío = desactiva fuegos)

def eonet():
    def work():
        events = []
        try:
            d = json.loads(get("https://eonet.gsfc.nasa.gov/api/v3/events?status=open&limit=120", 30))
            for e in d.get("events", []):
                cats = e.get("categories") or [{}]
                geo = (e.get("geometry") or [{}])[-1]
                coords = geo.get("coordinates") or []
                if len(coords) < 2:
                    continue
                events.append({
                    "id": e.get("id"), "title": e.get("title") or "",
                    "cat": cats[0].get("id") or "", "catTitle": cats[0].get("title") or "",
                    "lon": coords[0], "lat": coords[1],
                    "date": geo.get("date") or e.get("date") or "",
                    "url": "https://eonet.gsfc.nasa.gov/api/v3/events/" + (e.get("id") or ""),
                })
        except Exception:
            pass
        fires = []
        if FIRMS_KEY:
            try:
                raw = get("https://firms.modaps.eosdis.nasa.gov/api/area/csv/%s/VIIRS_SNPP_NRT/world/1" % FIRMS_KEY, 45)
                rows = list(csv.reader(io.StringIO(raw.decode("utf-8", "replace"))))
                for r in rows[1:501]:
                    if len(r) < 7:
                        continue
                    fires.append({"lat": float(r[0]), "lon": float(r[1]),
                                  "bright": r[2], "date": r[5]})
            except Exception:
                pass
        return {"events": events, "fires": fires}
    return cached("eonet", 600, work)

# ---------------- GDELT (eventos noticiosos globales) ----------------
GDELT_QUERY = "(ukraine OR gaza OR earthquake OR election)"

def gdelt():
    def work():
        u = ("https://api.gdeltproject.org/api/v2/doc/doc?query=" + urllib.parse.quote(GDELT_QUERY)
             + "&mode=ArtList&format=json&maxrecords=25&timespan=2d")
        try:
            d = json.loads(gdelt_api_get(u, 15))
        except Exception:
            return None
        items = []
        for a in (d.get("articles") or []):
            s = a.get("seendate") or ""
            date = (s[:4] + "-" + s[4:6] + "-" + s[6:8] + "T" +
                    s[9:11] + ":" + s[11:13] + ":" + s[13:15] + "Z") if len(s) >= 15 else ""
            items.append({
                "feed": "GDELT",
                "title": a.get("title") or "",
                "link": a.get("url") or "",
                "date": date or None,
                "desc": (" · ".join(x for x in (a.get("domain"), a.get("language"),
                                                a.get("sourcecountry")) if x))[:120],
            })
        return items
    # NO bloqueante: caché caliente → dato; si no, último conocido ya + refresco en background.
    # (GDELT limita a 1 pedido/5s y a veces tarda 10-25s: nunca debe frenar /api/news.)
    with _lock:
        hit = _cache.get("gdelt")
        if hit and hit[0] > time.time():
            return hit[1]
        stale = hit[1] if hit else []
        if "gdelt" not in _refreshing:
            _refreshing.add("gdelt")
            def bg():
                try:
                    val = work()
                    if val:  # solo se cachean resultados con datos
                        with _lock:
                            _cache["gdelt"] = (time.time() + 900, val)
                except Exception:
                    pass
                finally:
                    with _lock:
                        _refreshing.discard("gdelt")
            threading.Thread(target=bg, daemon=True).start()
        return stale

# ---------------- focos de conflicto dinámicos (GDELT 2.0 export CSV) ----------------
# Clasificador determinístico: cada evento GDELT trae 3 bloques geográficos
# (Actor1Geo cols 35-42, Actor2Geo 43-50, ActionGeo 51-58). Un foco se coloca en
# TODOS los lugares donde ocurre o participa el conflicto (p.ej. "Trump bombardea
# Cuba" → Cuba Y EE. UU.), no en el país de la medio. Filtro: QuadClass 3/4
# (conflicto verbal/material). Se descargan los export CSV de 15 min de las
# últimas 48 h; el cache es incremental (solo se descargan tramos nuevos).
GDELT_EXPORT_BASE = "https://data.gdeltproject.org/gdeltv2/"
EXPORT_SLOTS = 192                    # 48 h en tramos de 15 min
_export_agg = {}                      # url → {cc: [eventos, puntos, muestras]}
_export_lock = threading.Lock()

# centroides aprox. de países (clave: nombre en inglés, como lo devuelve GDELT)
COUNTRY_CENTROIDS = {
    "ukraine": (48.4, 31.2), "russia": (55.8, 37.6), "belarus": (53.7, 27.9),
    "israel": (31.4, 35.0), "palestine": (31.9, 35.2), "gaza": (31.5, 34.5),
    "lebanon": (33.9, 35.9), "syria": (34.8, 38.9), "iraq": (33.2, 43.7),
    "iran": (32.4, 53.7), "turkey": (38.9, 35.2), "egypt": (26.8, 30.8),
    "libya": (27.0, 17.2), "sudan": (15.6, 30.2), "south sudan": (6.9, 31.6),
    "ethiopia": (9.1, 40.5), "somalia": (5.2, 46.2), "eritrea": (15.2, 39.8),
    "yemen": (15.4, 44.1), "saudi arabia": (23.9, 45.1),
    "myanmar": (19.8, 96.2), "afghanistan": (33.9, 67.7), "pakistan": (30.4, 69.3),
    "india": (22.4, 78.9), "china": (35.9, 104.2), "north korea": (40.3, 127.0),
    "south korea": (36.5, 127.9), "japan": (36.2, 138.3),
    "bangladesh": (23.7, 90.4), "philippines": (12.9, 121.8),
    "indonesia": (-2.5, 118.0), "thailand": (15.9, 101.0), "vietnam": (16.2, 106.3),
    "cambodia": (12.6, 104.8), "laos": (19.9, 102.5), "nepal": (28.4, 84.1),
    "sri lanka": (7.9, 80.8),
    "democratic republic of the congo": (-2.9, 23.7), "congo": (-1.0, 17.0),
    "republic of the congo": (-0.2, 15.8), "chad": (15.5, 18.7), "mali": (17.6, -2.0),
    "burkina faso": (12.2, -1.7), "niger": (17.6, 9.4), "nigeria": (9.1, 8.7),
    "cameroon": (5.7, 12.4), "central african republic": (6.6, 20.9),
    "uganda": (1.4, 32.3), "kenya": (-0.0, 37.9), "rwanda": (-1.9, 29.9),
    "burundi": (-3.4, 29.9), "mozambique": (-18.7, 35.5), "angola": (-12.3, 17.9),
    "zambia": (-13.1, 27.8), "zimbabwe": (-19.0, 29.2), "malawi": (-13.3, 34.3),
    "tanzania": (-6.4, 34.9), "madagascar": (-18.8, 47.3),
    "haiti": (18.9, -72.7), "dominican republic": (18.7, -70.2),
    "cuba": (21.5, -79.0), "venezuela": (7.0, -66.0), "colombia": (3.9, -73.1),
    "peru": (-9.2, -75.0), "ecuador": (-1.8, -78.8), "bolivia": (-16.3, -63.6),
    "brazil": (-10.8, -52.8), "argentina": (-35.9, -63.1), "chile": (-35.7, -71.3),
    "paraguay": (-23.4, -58.4), "uruguay": (-32.5, -55.8), "mexico": (23.6, -102.6),
    "guatemala": (15.8, -90.2), "honduras": (15.2, -86.4), "el salvador": (13.8, -88.9),
    "nicaragua": (12.9, -85.2), "panama": (8.5, -80.1), "costa rica": (9.7, -83.8),
    "united states": (39.8, -98.7), "canada": (56.1, -106.3),
    "united kingdom": (54.0, -2.5), "france": (46.6, 2.2), "germany": (51.2, 10.5),
    "poland": (51.9, 19.1), "spain": (40.3, -3.7), "portugal": (39.7, -8.0),
    "italy": (42.8, 12.8), "greece": (39.1, 22.0),
    "netherlands": (52.1, 5.4), "belgium": (50.5, 4.5), "switzerland": (46.8, 8.2),
    "austria": (47.5, 14.6), "czechia": (49.8, 15.5), "czech republic": (49.8, 15.5),
    "hungary": (47.2, 19.5), "romania": (45.9, 25.0), "bulgaria": (42.7, 25.5),
    "serbia": (44.0, 21.0), "croatia": (45.1, 15.2), "bosnia and herzegovina": (43.9, 17.7),
    "bosnia": (43.9, 17.7), "kosovo": (42.6, 20.9), "albania": (41.2, 20.2),
    "north macedonia": (41.6, 21.7), "slovakia": (48.7, 19.7),
    "slovenia": (46.2, 15.0), "moldova": (47.4, 28.4), "estonia": (58.6, 25.0),
    "latvia": (56.9, 24.6), "lithuania": (55.2, 23.9),
    "georgia": (42.3, 43.4), "armenia": (40.1, 45.0), "azerbaijan": (40.1, 47.6),
    "kazakhstan": (48.0, 67.0), "uzbekistan": (41.4, 64.6),
    "turkmenistan": (38.9, 59.6), "tajikistan": (38.9, 71.3), "kyrgyzstan": (41.5, 74.8),
    "australia": (-25.3, 133.8), "new zealand": (-41.8, 172.8),
    "papua new guinea": (-6.3, 143.9), "fiji": (-17.7, 178.1),
    "norway": (60.5, 8.5), "sweden": (62.2, 17.4), "finland": (63.2, 26.8),
    "denmark": (56.3, 9.5), "iceland": (64.9, -18.6),
    "algeria": (28.0, 2.7), "morocco": (31.8, -7.1), "tunisia": (33.9, 9.5),
    "senegal": (14.5, -14.5), "ghana": (7.9, -1.0), "ivory coast": (7.5, -5.5),
    "côte d'ivoire": (7.5, -5.5), "guinea": (11.6, -10.0), "liberia": (6.4, -9.4),
    "sierra leone": (8.5, -11.8), "benin": (9.3, 2.3), "togo": (8.6, 1.0),
    "gabon": (-0.8, 11.6), "equatorial guinea": (1.7, 10.3),
    "namibia": (-22.1, 17.3), "botswana": (-22.2, 24.7), "south africa": (-28.5, 25.1),
    "lesotho": (-29.6, 28.2), "eswatini": (-26.5, 31.5), "swaziland": (-26.5, 31.5),
    "bahrain": (26.0, 50.6), "qatar": (25.4, 51.2), "united arab emirates": (23.4, 53.8),
    "oman": (21.5, 56.0), "kuwait": (29.3, 47.5), "jordan": (30.6, 36.2),
    "ireland": (53.4, -8.0), "malaysia": (4.2, 102.0), "singapore": (1.35, 103.8),
    "taiwan": (23.7, 121.0), "mongolia": (46.9, 103.8), "mauritania": (20.3, -10.4),
    "jamaica": (18.1, -77.3), "trinidad and tobago": (10.4, -61.3), "guyana": (5.0, -58.9),
    "suriname": (4.0, -56.0), "andorra": (42.5, 1.6), "bahamas": (24.3, -76.6),
    "belize": (17.2, -88.7), "bhutan": (27.5, 90.4), "cape verde": (15.1, -23.6),
    "comoros": (-11.7, 43.3), "cyprus": (35.1, 33.4), "djibouti": (11.8, 42.6),
    "gambia": (13.4, -15.4), "solomon islands": (-9.6, 160.2),
}

# códigos de país de GDELT (FIPS) → nombre tal cual en COUNTRY_CENTROIDS
_CC_INFO = {
    "af": "afghanistan", "al": "albania", "ag": "algeria", "an": "andorra",
    "ao": "angola", "ar": "argentina", "am": "armenia", "as": "australia",
    "au": "austria", "aj": "azerbaijan", "bf": "bahamas", "ba": "bahrain",
    "bo": "belarus", "be": "belgium", "bh": "belize", "bn": "benin",
    "bt": "bhutan", "bl": "bolivia", "bk": "bosnia", "bc": "botswana",
    "br": "brazil", "bu": "bulgaria", "uv": "burkina faso", "bd": "burundi",
    "cb": "cambodia", "cm": "cameroon", "ca": "canada", "cv": "cape verde",
    "cf": "republic of the congo", "cd": "chad", "ch": "china", "ez": "czech republic",
    "ci": "chile", "cn": "comoros", "co": "colombia", "cg": "democratic republic of the congo",
    "cs": "costa rica", "hr": "croatia", "cu": "cuba", "cy": "cyprus",
    "da": "denmark", "dj": "djibouti", "dr": "dominican republic",
    "ec": "ecuador", "eg": "egypt", "es": "el salvador", "ek": "equatorial guinea",
    "er": "eritrea", "en": "estonia", "et": "ethiopia", "fj": "fiji",
    "fi": "finland", "fr": "france", "ga": "gambia", "de": "germany",
    "gh": "ghana", "gr": "greece", "gt": "guatemala", "gm": "guinea",
    "gy": "guyana", "ha": "haiti", "ho": "honduras", "hu": "hungary",
    "ic": "iceland", "in": "india", "id": "indonesia", "ir": "iran",
    "iz": "iraq", "ei": "ireland", "is": "israel", "it": "italy",
    "iv": "côte d'ivoire", "jm": "jamaica", "ja": "japan", "jo": "jordan",
    "kz": "kazakhstan", "ke": "kenya", "kn": "north korea", "ks": "south korea",
    "kv": "kosovo", "ku": "kuwait", "la": "laos", "lv": "latvia",
    "le": "lebanon", "li": "liberia", "ly": "libya", "lh": "lithuania",
    "mk": "north macedonia", "mg": "madagascar", "mi": "malawi",
    "my": "malaysia", "ml": "mali", "mr": "mauritania", "mx": "mexico",
    "md": "moldova", "mn": "mongolia", "mo": "morocco", "mz": "mozambique",
    "bm": "myanmar", "wa": "namibia", "np": "nepal", "nl": "netherlands",
    "nz": "new zealand", "nu": "nicaragua", "ng": "niger", "ni": "nigeria",
    "no": "norway", "mu": "oman", "pk": "pakistan", "pm": "panama",
    "pp": "papua new guinea", "pa": "paraguay", "pe": "peru",
    "rp": "philippines", "pl": "poland", "po": "portugal", "qa": "qatar",
    "ro": "romania", "rs": "russia", "rw": "rwanda", "sa": "saudi arabia",
    "sg": "senegal", "ri": "serbia", "sl": "sierra leone", "sn": "singapore",
    "lo": "slovakia", "si": "slovenia", "bp": "solomon islands",
    "so": "somalia", "sf": "south africa", "su": "sudan", "od": "south sudan",
    "ns": "suriname", "sz": "swaziland", "sw": "sweden", "se": "switzerland",
    "sy": "syria", "tw": "taiwan", "ti": "tajikistan", "tz": "tanzania",
    "th": "thailand", "tg": "togo", "td": "trinidad and tobago",
    "ts": "tunisia", "tu": "turkey", "tk": "turkmenistan", "ug": "uganda",
    "ae": "united arab emirates", "uk": "united kingdom",
    "us": "united states", "uy": "uruguay", "uz": "uzbekistan",
    "up": "ukraine", "sp": "spain",
    "ve": "venezuela", "vm": "vietnam", "we": "palestine", "ym": "yemen",
    "za": "zambia", "zi": "zimbabwe",
}
# Guardarraímulas de deriva entre ambas tablas: todo valor de _CC_INFO debe
# tener centroide (si no, el país se descarta en silencio en hotspots()).
_CC_MISSING = sorted(v for v in _CC_INFO.values() if v not in COUNTRY_CENTROIDS)
if _CC_MISSING:
    raise SystemExit("_CC_INFO sin centroides: " + ", ".join(_CC_MISSING))

def _gdelt_cached(key, ttl, work, inline=False):
    """Cache para queries GDELT. inline=False (no bloqueante): caché caliente →
    dato; si no, último conocido ya + refresco en background. inline=True
    (buckets del timeline): en miss frío corre work INLINE (los slots CSV suelen
    estar ya en _export_agg; no pasan por el gate de 5.5s de la doc API) y
    cachea incluso [] con TTL corto (hora quieta no se refetchea para siempre);
    si work falla devuelve el último conocido — nunca lanza (nunca 500)."""
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] > time.time():
            return hit[1]
        stale = hit[1] if hit else []
    if inline:
        try:
            val = work()
            if val is None:
                val = stale
        except Exception:
            val = stale
        with _lock:
            _cache[key] = (time.time() + ttl, val)
        return val
    with _lock:
        if key not in _refreshing:
            _refreshing.add(key)
            def bg():
                try:
                    val = work()
                    if val:  # solo se cachean resultados con datos
                        with _lock:
                            _cache[key] = (time.time() + ttl, val)
                except Exception:
                    pass
                finally:
                    with _lock:
                        _refreshing.discard(key)
            threading.Thread(target=bg, daemon=True).start()
        return stale

def _gdelt_latest():
    """Datetime UTC (naive) del último tramo de 15 min de export CSV
    disponible, según lastupdate.txt; None si no se puede leer."""
    txt = get(GDELT_EXPORT_BASE + "lastupdate.txt", 15).decode("utf-8", "replace")
    m = re.search(r"(\d{14})\.export\.CSV\.zip", txt)
    if not m:
        return None
    return datetime.datetime.strptime(m.group(1), "%Y%m%d%H%M%S")

def _gdelt_slots(n):
    """URLs de los últimos n tramos de 15 min de export CSV de GDELT
    (el más reciente primero), según lastupdate.txt."""
    latest = _gdelt_latest()
    if latest is None:
        return []
    return [GDELT_EXPORT_BASE +
            (latest - datetime.timedelta(minutes=15 * i)).strftime("%Y%m%d%H%M%S") +
            ".export.CSV.zip" for i in range(n)]

def _export_fetch(url):
    """Descarga un tramo de 15 min y agrega sus eventos de conflicto (QuadClass
    3/4) por lugar: cada evento aporta hasta 3 lugares (ActionGeo pesa 3, los
    actores 1). Devuelve {cc: [eventos, puntos, [(url, fecha), ...]]} o None."""
    try:
        z = zipfile.ZipFile(io.BytesIO(get(url, 20)))
        rows = csv.reader(io.TextIOWrapper(z.open(z.namelist()[0]),
                                           encoding="utf-8", errors="replace"),
                          delimiter="\t")
        agg = {}
        for r in rows:
            if len(r) < 61 or r[29].strip() not in ("3", "4"):
                continue
            places = {}                       # cc → peso (ActionGeo tiene prioridad)
            for cc_col, w in ((53, 3), (37, 1), (45, 1)):
                cc = r[cc_col].strip().upper()
                if cc:
                    places[cc] = max(places.get(cc, 0), w)
            d = r[59].strip()
            fecha = (d[:4] + "-" + d[4:6] + "-" + d[6:8] + "T" + d[8:10] + ":" +
                     d[10:12] + ":" + d[12:14] + "Z") if len(d) == 14 else ""
            src = r[60].strip()
            for cc, w in places.items():
                e = agg.setdefault(cc, [0, 0, []])
                e[0] += 1
                e[1] += w
                if src and len(e[2]) < 3 and all(u != src for u, _ in e[2]):
                    e[2].append((src, fecha))
        return agg
    except Exception:
        return None

def _export_ensure(urls):
    """Descarga en paralelo los tramos que falten del caché incremental y
    poda a los 400 más nuevos."""
    with _export_lock:
        missing = [u for u in urls if u not in _export_agg]
    if missing:
        with ThreadPoolExecutor(max_workers=6) as ex:
            results = list(ex.map(_export_fetch, missing))
        with _export_lock:
            for u, agg in zip(missing, results):
                if agg is not None:
                    _export_agg[u] = agg
            keys = sorted(_export_agg)          # podar: dejar los 400 más nuevos
            for u in keys[:-400]:
                del _export_agg[u]

def _export_aggregate(urls):
    """Suma por país (cc) los agregados de los tramos dados (mismos counts,
    pesos y hasta 3 muestras únicas) y devuelve los focos ordenados por
    score/count, top 40."""
    with _export_lock:
        agg = {}
        for u in urls:
            for cc, (n, pts, samples) in (_export_agg.get(u) or {}).items():
                e = agg.setdefault(cc, [0, 0, []])
                e[0] += n
                e[1] += pts
                for s in samples:
                    if len(e[2]) < 3 and all(u != s[0] for u, _ in e[2]):
                        e[2].append(s)
    out = []
    for cc, (n, pts, samples) in agg.items():
        name = _CC_INFO.get(cc.lower())
        cen = COUNTRY_CENTROIDS.get(name) if name else None
        if not cen:
            continue
        out.append({
            "country": name.title(),
            "count": n,
            "score": pts,
            "lat": cen[0], "lon": cen[1],
            "sample": [{"title": urllib.parse.urlsplit(u).netloc or u,
                        "link": u, "date": f} for u, f in samples],
        })
    out.sort(key=lambda x: (-x["score"], -x["count"]))
    return out[:40]

def hotspots(t=None):
    """Focos de conflicto 100% dinámicos: eventos GDELT 2.0 de las últimas 48 h
    (QuadClass 3/4) colocados en el lugar real del evento (ActionGeo) y en el de
    sus actores — una noticia puede generar varios focos. Descarga incremental:
    tras la primera, solo se traen los tramos nuevos. Con t (ISO, se alinea a
    15 min): focos de la ventana de 1 h que termina en t (timeline 48 h) —
    t inválido o fuera de las 48 h → lista vacía; t futuro (slider en "ahora")
    → se clampa al último tramo disponible. Nunca excepción."""
    if t:
        try:
            dt = datetime.datetime.fromisoformat(t.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
            dt = dt.replace(minute=dt.minute - dt.minute % 15, second=0, microsecond=0)
        except ValueError:
            return []
        latest = None
        if dt > datetime.datetime.utcnow() - datetime.timedelta(hours=2):
            # t reciente (puede ser futuro vs el export, que atrasa 15-45 min):
            # leer lastupdate.txt y clamp. Para t viejo se evita el fetch → el
            # hit de caché del timeline responde <100ms.
            try:
                latest = _gdelt_latest()
            except Exception:
                latest = None
            if latest is not None and dt > latest:
                dt = latest                      # t futuro → clamp al último tramo
        iso = dt.strftime("%Y-%m-%dT%H:%M")     # clave de caché por bucket alineado
        def work():
            try:
                lat = latest if latest is not None else _gdelt_latest()
                if lat is None or not (lat - datetime.timedelta(hours=47, minutes=15) <= dt <= lat):
                    return []
                urls = [GDELT_EXPORT_BASE +
                        (dt - datetime.timedelta(minutes=m)).strftime("%Y%m%d%H%M%S") +
                        ".export.CSV.zip" for m in (45, 30, 15, 0)]
                _export_ensure(urls)
                return _export_aggregate(urls)
            except Exception:
                return []
        return _gdelt_cached("hotspots:b:" + iso, 900, work, inline=True)
    def work():
        try:
            urls = _gdelt_slots(EXPORT_SLOTS)
        except Exception:
            return None
        if not urls:
            return None
        _export_ensure(urls)
        with _export_lock:
            keys = list(_export_agg)              # snapshot: todos los tramos en caché
        out = _export_aggregate(keys)
        return out or None
    return _gdelt_cached("hotspots", 900, work)

def gdelt_search(q):
    """Búsqueda de artículos en GDELT para un término (fallback cuando la
    cartelera RSS no tiene nada). La 1ª llamada bloquea (GDELT tarda); luego
    queda cacheada 900s por término."""
    q = re.sub(r"[^\w\s.\-]", " ", q).strip()[:80]
    if not q:
        return []
    key = "gdeltq:" + q.lower()
    def work():
        u = ("https://api.gdeltproject.org/api/v2/doc/doc?query=" + urllib.parse.quote(q)
             + "&mode=ArtList&format=json&maxrecords=25&timespan=7d")
        try:
            d = json.loads(gdelt_api_get(u, 20))
        except Exception:
            return []
        items = []
        for a in (d.get("articles") or []):
            s = a.get("seendate") or ""
            date = (s[:4] + "-" + s[4:6] + "-" + s[6:8] + "T" +
                    s[9:11] + ":" + s[11:13] + ":" + s[13:15] + "Z") if len(s) >= 15 else ""
            items.append({
                "feed": "GDELT",
                "title": a.get("title") or "",
                "link": a.get("url") or "",
                "date": date or None,
                "desc": (" · ".join(x for x in (a.get("domain"), a
                                                .get("language")) if x))[:120],
            })
        return items
    with _lock:                      # cache caliente → dato
        hit = _cache.get(key)
        if hit and hit[0] > time.time():
            return hit[1]
    val = work()                     # bloquea solo la 1ª vez (GDELT tarda)
    if val:                          # solo se cachean resultados con datos
        with _lock:
            _cache[key] = (time.time() + 900, val)
    return val

# ---------------- ciberseguridad: vulnerabilidades ----------------
def _score_from_metrics(metrics):
    for k in ("cvssMetricV40", "cvssMetricV31", "cvssMetricV3", "cvssMetricV2"):
        m = (metrics or {}).get(k)
        if m:
            try:
                cd = m[0].get("cvssData") or {}
                if cd.get("baseScore") is not None:
                    return cd["baseScore"]
            except Exception:
                pass
    return None

def cves(n=40):
    def work():
        # 1) GitHub Security Advisories (incluye CVEs, sin key)
        try:
            data = json.loads(get("https://api.github.com/advisories?per_page=%d" % n, 25))
            out = []
            for a in data if isinstance(data, list) else []:
                out.append({
                    "id": a.get("cve_id") or a.get("ghsa_id"),
                    "published": (a.get("published_at") or "")[:10],
                    "desc": (a.get("summary") or "")[:300],
                    "score": ((a.get("cvss") or {}).get("score")),
                    "url": a.get("html_url") or "",
                })
            if out:
                return out
        except Exception:
            pass
        # 2) NVD API 2.0 (NIST)
        try:
            data = json.loads(get(
                "https://services.nvd.nist.gov/rest/json/cves/2.0?resultsPerPage=200&noRejected", 30))
            out = []
            for v in data.get("vulnerabilities", []):
                c = v.get("cve", {})
                ds = c.get("descriptions") or []
                out.append({
                    "id": c.get("id"),
                    "published": (c.get("published") or "")[:10],
                    "desc": (ds[0].get("value") if ds else "")[:300],
                    "score": _score_from_metrics(c.get("metrics")),
                    "url": "https://www.cve.org/CVERecord?id=" + (c.get("id") or ""),
                })
            out.sort(key=lambda x: x["published"] or "", reverse=True)
            if out:
                return out[:n]
        except Exception:
            pass
        # 3) CIRCL (últimos modificados)
        try:
            data = json.loads(get("https://cve.circl.lu/api/last/%d" % n, 25))
            out = []
            for x in data if isinstance(data, list) else []:
                cna = ((x.get("containers") or {}).get("cna") or {})
                ds = cna.get("descriptions") or []
                score = None
                for m in cna.get("metrics") or []:
                    for k in ("cvssV3_1", "cvssV3", "cvssV2"):
                        if (m.get(k) or {}).get("baseScore") is not None:
                            score = m[k]["baseScore"]
                out.append({
                    "id": x.get("id"),
                    "published": (x.get("published") or "")[:10],
                    "desc": re.sub(r"\s+", " ", (ds[0].get("value") if ds else ""))[:300],
                    "score": score,
                    "url": "https://www.cve.org/CVERecord?id=" + (x.get("id") or ""),
                })
            return out
        except Exception as e:
            return {"error": str(e)[:200]}
    return cached("cves:%d" % n, 900, work)

# ---------------- ciberseguridad: IPs de ataque (abuse.ch + Spamhaus + geo) ----------------
_IP_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")

def _csv_ips(url, src, limit=60):
    out = []
    try:
        for line in get(url, 25).decode("utf-8", "replace").splitlines():
            if line.startswith("#") or not line.strip():
                continue
            m = _IP_RE.search(line)
            if not m:
                continue
            out.append({"ip": m.group(1), "src": src, "extra": ""})
            if len(out) >= limit:
                break
    except Exception:
        pass
    return out

def _feodo(limit=100):
    out = []
    try:
        import csv as _csv
        text = get("https://feodotracker.abuse.ch/downloads/ipblocklist.csv", 25).decode("utf-8", "replace")
        rows = [r for r in _csv.reader(l for l in text.splitlines() if not l.startswith("#")) if r]
        hdr, data = rows[0], rows[1:]
        i_ip, i_st, i_mw = hdr.index("dst_ip"), hdr.index("c2_status"), hdr.index("malware")
        online = [r for r in data if r[i_st] == "online"] or data
        for r in online[:limit]:
            out.append({"ip": r[i_ip], "src": "Feodo C2", "extra": (r[i_mw] or "")[:40]})
    except Exception:
        pass
    return out

def _spamhaus(limit=80):
    out = []
    try:
        for line in get("https://www.spamhaus.org/drop/drop.txt", 25).decode("utf-8", "replace").splitlines():
            line = line.strip()
            if not line or line.startswith(";"):
                continue
            cidr = line.split(";")[0].strip()
            if "/" not in cidr:
                continue
            m = _IP_RE.match(cidr)
            if m:
                out.append({"ip": m.group(1), "src": "Spamhaus DROP", "extra": ""})
            if len(out) >= limit:
                break
    except Exception:
        pass
    return out

def _threatfox(limit=30):
    out = []
    try:
        req = urllib.request.Request("https://threatfox-api.abuse.ch/api/v1/",
            data=json.dumps({"query": "get_iocs", "days": 7}).encode(),
            headers={"Content-Type": "application/json", **UA})
        data = json.loads(urllib.request.urlopen(req, timeout=25).read())
        for ioc in data.get("data") or []:
            m = _IP_RE.search(str(ioc.get("ioc") or ""))
            if m:
                out.append({"ip": m.group(1), "src": "ThreatFox",
                            "extra": (ioc.get("malware") or "")[:40]})
            if len(out) >= limit:
                break
    except Exception:
        pass
    return out

def attacks():
    def work():
        items = _feodo() + _spamhaus() + _threatfox() + \
                _csv_ips("https://sslbl.abuse.ch/blacklist/sslipblacklist.csv", "SSLBL")
        seen, out = set(), []
        for it in items:
            if it["ip"] in seen:
                continue
            seen.add(it["ip"]); out.append(it)
        out = out[:220]
        try:
            req = urllib.request.Request(
                "http://ip-api.com/batch?fields=query,country,lat,lon,org",
                data=json.dumps([o["ip"] for o in out]).encode(),
                headers={"Content-Type": "application/json", **UA})
            for o, g in zip(out, json.loads(urllib.request.urlopen(req, timeout=25).read())):
                if g.get("lat") is not None:
                    o["lat"], o["lon"] = g["lat"], g["lon"]
                    o["country"], o["org"] = g.get("country", ""), g.get("org", "")
        except Exception:
            pass
        return [o for o in out if o.get("lat") is not None]
    return cached("attacks", 3600, work)

# ---------------- indicadores globales (Banco Mundial + OWID) ----------------
def _wb(indicator):
    d = json.loads(get("https://api.worldbank.org/v2/country/WLD/indicator/%s?format=json&per_page=5" % indicator, 25))
    rows = [r for r in d[1] if r.get("value") is not None]
    return rows[0]

def _owid_sum(slug):
    import csv as _csv, io
    text = get("https://ourworldindata.org/grapher/%s.csv" % slug, 40).decode("utf-8", "replace")
    rows = list(_csv.reader(io.StringIO(text)))
    hdr = rows[0]
    yi, vi = hdr.index("Year"), len(hdr) - 1
    world, best_year, per_country = None, 0, {}
    for r in rows[1:]:
        if len(r) <= vi:
            continue
        try:
            y, v = int(r[yi]), float(r[vi])
        except Exception:
            continue
        if r[0] == "World":
            world = (y, v)
        per_country[y] = per_country.get(y, 0.0) + v
        best_year = max(best_year, y)
    if world:
        return world
    return best_year, per_country.get(best_year)

def global_stats():
    def work():
        out = {}
        try:
            r = _wb("SP.POP.TOTL")
            out["population"] = {"value": r["value"], "year": r["date"]}
        except Exception:
            pass
        try:
            r = _wb("SP.DYN.LE00.IN")
            out["life_expectancy"] = {"value": round(r["value"], 1), "year": r["date"]}
        except Exception:
            pass
        try:
            y, v = _owid_sum("annual-co2-emissions-per-country")
            out["co2"] = {"value": v, "year": str(y)}
        except Exception:
            pass
        try:
            y, v = _owid_sum("number-of-deaths")
            out["deaths"] = {"value": v, "year": str(y)}
        except Exception:
            pass
        return out
    return cached("global", 86400, work)

# ---------------- robos / crímenes (police.uk, Londres) ----------------
def crime():
    def work():
        today = time.gmtime()
        y, mo = today.tm_year, today.tm_mon
        for _ in range(5):
            mo -= 1
            if mo == 0:
                mo, y = 12, y - 1
            try:
                data = json.loads(get(
                    "https://data.police.uk/api/crimes-street/all-crime?lat=51.5074&lng=-0.1278&date=%04d-%02d" % (y, mo), 30))
            except Exception:
                continue
            if isinstance(data, list) and data:
                cats = {}
                for c in data:
                    k = c.get("category", "?")
                    cats[k] = cats.get(k, 0) + 1
                top = sorted(cats.items(), key=lambda kv: -kv[1])[:8]
                return {"month": "%04d-%02d" % (y, mo), "total": len(data),
                        "categories": [{"name": k, "count": v} for k, v in top]}
        return {"error": "sin datos"}
    return cached("crime", 86400, work)

# ---------------- bases militares (OpenStreetMap/Overpass) ----------------
def bases(s=None, w=None, n=None, e=None):
    """Bases aéreas/navales dentro del bbox del mapa (el frontend lo manda)."""
    if s is None: s, w, n, e = -90, -180, 90, 180
    s, w, n, e = (round(x, 3) for x in (s, w, n, e))
    def work():
        query = ('[out:json][timeout:25];(nwr["military"~"^(airbase|airfield|naval_base|barracks)$"]'
                 '(%s,%s,%s,%s););out center tags 1200;' % (s, w, n, e))
        req = urllib.request.Request(
            "https://overpass-api.de/api/interpreter", data=query.encode(),
            headers={"User-Agent": "PanelPentagon/1.0 (dashboard local)",
                     "Content-Type": "application/x-www-form-urlencoded"})
        data = json.loads(urllib.request.urlopen(req, timeout=40).read())
        out = []
        for el in data.get("elements", []):
            tags = el.get("tags") or {}
            lat = el.get("lat") or (el.get("center") or {}).get("lat")
            lon = el.get("lon") or (el.get("center") or {}).get("lon")
            if lat is None or lon is None:
                continue
            out.append({"lat": round(lat, 4), "lon": round(lon, 4),
                        "name": tags.get("name") or "Base militar",
                        "type": tags.get("military") or "military",
                        "operator": tags.get("operator") or ""})
        return {"bases": out[:1200], "count": len(out)}
    return cached("bases:%s,%s,%s,%s" % (s, w, n, e), 3600, work)

# ---------------- barcos (AIS vía aisstream.io, WebSocket mínimo) ----------------
AIS_KEY = ""  # key gratis en https://aisstream.io (vacío = capa desactivada)

def _ws_messages(url, deadline_s, max_msgs=4000, subscribe=None):
    """Cliente WebSocket mínimo con stdlib: entrega mensajes de texto y cierra."""
    import ssl, base64, hashlib, struct, socket
    m = urllib.parse.urlparse(url)
    host, path = m.netloc, m.path + (("?" + m.query) if m.query else "")
    sock = socket.create_connection((host, m.port or 443), timeout=15)
    sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
    key = base64.b64encode(hashlib.sha1(url.encode()).digest()[:16]).decode()
    sock.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\n"
                  "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
                  "Sec-WebSocket-Version: 13\r\n\r\n" % (path, host, key)).encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
    if b"101" not in buf.split(b"\r\n")[0]:
        raise RuntimeError("handshake falló")
    if subscribe:  # frame de texto ENMASCARADO (client→server, RFC 6455)
        data = subscribe.encode()
        mask = hashlib.sha1(str(time.time()).encode()).digest()[:4]
        n = len(data)
        if n < 126:
            head = bytes([0x81, 0x80 | n])
        elif n < 65536:
            head = bytes([0x81, 0x80 | 126]) + struct.pack(">H", n)
        else:
            head = bytes([0x81, 0x80 | 127]) + struct.pack(">Q", n)
        sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))
    sock.settimeout(max(2, int(deadline_s - time.time())))
    msgs = []
    try:
        while len(msgs) < max_msgs:
            head = _readn(sock, 2)
            if not head:
                break
            opcode, length = head[0] & 0x0F, head[1] & 0x7F
            if length == 126:
                length = struct.unpack(">H", _readn(sock, 2))[0]
            elif length == 127:
                length = struct.unpack(">Q", _readn(sock, 8))[0]
            payload = _readn(sock, length) if length else b""
            if opcode == 8:  # close
                break
            if opcode == 1 and payload:
                msgs.append(payload.decode("utf-8", "replace"))
                if time.time() > deadline_s:
                    break
    finally:
        try:
            sock.close()
        except Exception:
            pass
    return msgs

def _readn(sock, n):
    out = b""
    while len(out) < n:
        chunk = sock.recv(n - len(out))
        if not chunk:
            break
        out += chunk
    return out

def ships():
    def work():
        if not AIS_KEY:
            return {"ships": [], "note": "requiere key gratuita de aisstream.io"}
        deadline = time.time() + 14
        url = "wss://message.api.aisstream.io/?apiKey=" + urllib.parse.quote(AIS_KEY)
        ships_list, seen = [], set()
        try:
            # BoundingBoxes vacío = suscripción al mundo entero (docs aisstream.io)
            msgs = _ws_messages(url, deadline, subscribe='{"BoundingBoxes":[]}')
            for raw in msgs:
                try:
                    d = json.loads(raw)
                except Exception:
                    continue
                lat, lon = d.get("lat"), d.get("lon")
                if lat is None or lon is None:
                    continue
                mmsi = d.get("mmsi") or d.get("MMSI")
                k = (mmsi, round(lat, 1), round(lon, 1))
                if k in seen:
                    continue
                seen.add(k)
                ships_list.append({"lat": lat, "lon": lon,
                                   "name": d.get("vessel_name") or d.get("shipName") or "",
                                   "mmsi": mmsi,
                                   "sog": d.get("speed_over_ground") or d.get("SOG")})
                if len(ships_list) >= 3000:
                    break
        except Exception as e:
            return {"ships": ships_list, "error": str(e)[:200]}
        return {"ships": ships_list}
    return cached("ships", 300, work)

# ---------------- gasto militar (Banco Mundial) ----------------
MIL_COUNTRIES = "USA;CHN;RUS;UKR;IND;DEU;FRA;GBR;JPN;SAU;TUR;POL;ISR;BRA;ITA;CAN;KOR;AUS"

def milspend():
    def work():
        def latest(indicator):
            d = json.loads(get(
                "https://api.worldbank.org/v2/country/%s/indicator/%s"
                "?format=json&per_page=200&date=2019:2024" % (MIL_COUNTRIES, indicator), 30))
            out = {}
            for r in (d[1] or []):
                c = r.get("countryiso3code")
                if c and r.get("value") is not None:
                    prev = out.get(c)
                    if not prev or r["date"] >= prev[0]:
                        out[c] = (r["date"], r["value"])
            return out
        with ThreadPoolExecutor(2) as ex:  # en paralelo: el WB tarda ~40s en serie
            fu, fp = ex.submit(latest, "MS.MIL.XPND.CD"), ex.submit(latest, "MS.MIL.XPND.GD.ZS")
            usd, pct = fu.result(), fp.result()
        names = {"USA": "Estados Unidos", "CHN": "China", "RUS": "Rusia",
                 "UKR": "Ucrania", "IND": "India", "DEU": "Alemania",
                 "FRA": "Francia", "GBR": "Reino Unido", "JPN": "Japón",
                 "SAU": "Arabia Saudita", "TUR": "Turquía", "POL": "Polonia",
                 "ISR": "Israel", "BRA": "Brasil", "ITA": "Italia",
                 "CAN": "Canadá", "KOR": "Corea del Sur", "AUS": "Australia"}
        rows = []
        for c, (year, v) in usd.items():
            rows.append({"code": c, "name": names.get(c, c), "year": year,
                         "usd": v, "pct": (pct.get(c) or (None, None))[1]})
        rows.sort(key=lambda r: -r["usd"])
        return rows[:14]
    return cached("milspend", 86400, work)

# ---------------- HTTP ----------------
class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        try:
            if u.path == "/api/health":
                return self.send_json({"ok": True})
            if u.path == "/api/news":
                with ThreadPoolExecutor(9) as ex:
                    futs = [ex.submit(fetch_feed, nv[0], nv[1]) for nv in FEEDS.items()]
                    gfut = ex.submit(gdelt)
                    feeds = [f.result() for f in futs]
                g = gfut.result()
                if g:
                    feeds.append({"feed": "GDELT", "items": g})
                return self.send_json({"feeds": feeds, "ts": time.time()})
            if u.path == "/api/quotes":
                raw = q.get("symbols", [DEFAULT_SYMBOLS])[0]
                syms = [s.strip().upper() for s in raw.split(",") if s.strip()][:24]
                return self.send_json(quotes(syms))
            if u.path == "/api/fx":
                return self.send_json(fx())
            if u.path == "/api/flights":
                def f(key):
                    try:
                        return float(q[key][0])
                    except Exception:
                        return None
                return self.send_json(flights(f("lamin"), f("lamax"), f("lonmin"), f("lonmax")))
            if u.path == "/api/bsky":
                raw = q.get("handles", [",".join(BSKY_HANDLES)])[0]
                hs = [s.strip() for s in raw.split(",") if s.strip()][:6]
                return self.send_json(bsky(hs))
            if u.path == "/api/cves":
                return self.send_json(cves())
            if u.path == "/api/attacks":
                return self.send_json(attacks())
            if u.path == "/api/global":
                return self.send_json(global_stats())
            if u.path == "/api/crime":
                return self.send_json(crime())
            if u.path == "/api/quakes":
                return self.send_json(quakes())
            if u.path == "/api/iss":
                return self.send_json(iss())
            if u.path == "/api/weather":
                return self.send_json(weather())
            if u.path == "/api/marine":
                return self.send_json(marine())
            if u.path == "/api/eonet":
                return self.send_json(eonet())
            if u.path == "/api/space":
                return self.send_json(space())
            if u.path == "/api/launches":
                return self.send_json(launches())
            if u.path == "/api/donki":
                return self.send_json(donki())
            if u.path == "/api/aurora":
                return self.send_json(aurora())
            if u.path == "/api/radar":
                data = json.loads(get("https://api.rainviewer.com/public/weather-maps.json", 20))
                return self.send_json(data)
            if u.path == "/api/hotspots":
                t = (q.get("t") or [""])[0]
                return self.send_json({"hotspots": hotspots(t or None),
                                       **({"bucket": t} if t else {})})
            if u.path == "/api/gdeltsearch":
                return self.send_json({"items": gdelt_search((q.get("q") or [""])[0])})
            if u.path == "/api/bases":
                vals = []
                for key in ("s", "w", "n", "e"):
                    try:
                        vals.append(float(q[key][0]))
                    except Exception:
                        vals.append(None)
                return self.send_json(bases(*vals))
            if u.path == "/api/ships":
                return self.send_json(ships())
            if u.path == "/api/milspend":
                return self.send_json(milspend())
        except Exception as e:
            return self.send_json({"error": str(e)[:300]}, 500)
        # HTML con no-cache: que el navegador nunca use un index.html viejo
        # (si cachea el HTML anterior a un cambio, pediría tiles/URLs obsoletas).
        if u.path in ("/", "/index.html"):
            try:
                with open("index.html", "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            except Exception:
                pass
        return super().do_GET()

def main():
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print("Panel Global en http://localhost:%d  (Ctrl+C para salir)" % PORT)
    server.serve_forever()

if __name__ == "__main__":
    main()