#!/usr/bin/env python3
"""
Monitor de noticias sobre Anglo American en medios chilenos.

Consulta Google News, Bing News y feeds de medios, se queda con los medios nacionales
y compara con lo ya registrado para mostrar solo lo NUEVO. Solo biblioteca estándar (3.9+).

    python3 noticias.py actualizar                 # busca, guarda e lista lo nuevo
    python3 noticias.py ver ID [ID ...]            # detalle y link
    python3 noticias.py agregar --titulo T --url U --medio M [--fecha 2026-12-23T10:00:00Z]
    python3 noticias.py descartar ID [ID ...]      # falsos positivos: no vuelven a aparecer
    python3 noticias.py listar --limite 20

Códigos de salida: 0 = bien; 2 = ninguna fuente respondió (NO significa "sin noticias").
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

DATOS = Path(__file__).with_name("web-noticias") / "noticias.json"
UA = "Mozilla/5.0 (compatible; monitor-noticias/1.0)"
DIAS_HISTORIAL = 60
MAX_HISTORIAL = 4000

# Consultas a los buscadores: la empresa y sus operaciones en Chile.
CONSULTAS = [
    '"Anglo American"',
    '"Los Bronces" (mina OR minera OR Anglo)',
    '"El Soldado" (Anglo OR minera) Nogales',
    '"fundición Chagres"',
]
# Feeds propios de medios: se filtran por MENCION porque traen todos los temas.
FEEDS = ["https://www.mch.cl/feed/"]
MENCION = re.compile(r"anglo ?american|\blos bronces\b|fundicion chagres|anglo teck")

# Medios chilenos que no usan dominio .cl (todo .cl se acepta).
NACIONALES = {
    "emol.com", "latercera.com", "cnnchile.com", "lacuarta.com", "elmercurio.com",
    "elciudadano.com", "soychile.com", "eldesconcierto.com", "lasegunda.com",
    "nuevamineria.com", "portalminero.com", "mascontainer.com", "enestrado.com",
}
# Dominios .cl que no son prensa.
EXCLUIDOS = {"gob.cl", "angloamerican.cl", "angloamerican-chile.cl"}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def dominio(url: str) -> str:
    return re.sub(r"^www\d?\.", "", (urllib.parse.urlsplit(url).hostname or "").lower())


def en_lista(dom: str, lista: set) -> bool:
    return any(dom == d or dom.endswith("." + d) for d in lista)


def es_nacional(dom: str) -> bool:
    return not en_lista(dom, EXCLUIDOS) and (dom.endswith(".cl") or en_lista(dom, NACIONALES))


def clave(dom: str, titulo: str) -> str:
    # Mismo medio + comienzo del título: une la misma nota vista por dos buscadores.
    return hashlib.sha1(f"{dom}|{norm(titulo)[:60]}".encode()).hexdigest()[:10]


def fecha_iso(s: str | None) -> str | None:
    if not s:
        return None
    try:
        f = parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            f = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if f.tzinfo is None:
        f = f.replace(tzinfo=timezone.utc)
    return f.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def texto(s: str | None) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def leer_rss(xml: bytes, origen: str) -> list[dict]:
    """Convierte un RSS en noticias. origen: 'google', 'bing' o 'feed'."""
    salida = []
    for it in ET.fromstring(xml).iter("item"):
        campos = {h.tag.rsplit("}", 1)[-1].lower(): h for h in it}

        def val(n):
            return (campos[n].text or "").strip() if n in campos else ""

        titulo, url = texto(val("title")), val("link")
        fuente = campos.get("source")
        medio = texto(val("source"))
        dom = dominio(url)
        if origen == "google":
            # El link pasa por news.google.com; el medio real viene en <source url="...">.
            dom = dominio(fuente.get("url", "")) if fuente is not None else ""
            if medio and titulo.endswith(" - " + medio):
                titulo = titulo[: -len(medio) - 3]
        elif origen == "bing":
            real = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("url")
            if real:
                url, dom = real[0], dominio(real[0])
        resumen = "" if origen == "google" else texto(val("description"))[:400]
        if not titulo or not url.startswith(("https://", "http://")) or not dom:
            continue
        if origen == "feed" and not MENCION.search(norm(titulo + " " + resumen)):
            continue
        salida.append({"id": clave(dom, titulo), "titulo": titulo, "medio": medio or dom,
                       "dominio": dom, "url": url, "fecha": fecha_iso(val("pubdate")),
                       "resumen": resumen})
    return salida


def bajar(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def fuentes(dias: int):
    for q in CONSULTAS:
        # Google entrega máx. 100 por consulta y no por fecha: las ventanas cortas evitan
        # perder notas en días de mucha cobertura.
        for ventana in ("3h", "8h", f"{dias}d"):
            g = urllib.parse.urlencode({"q": f"{q} when:{ventana}", "hl": "es-419", "gl": "CL", "ceid": "CL:es-419"})
            yield "google", f"https://news.google.com/rss/search?{g}"
        b = urllib.parse.urlencode({"q": q, "format": "rss", "cc": "cl", "setlang": "es", "qft": 'sortbydate="1"'})
        yield "bing", f"https://www.bing.com/news/search?{b}"
    for f in FEEDS:
        yield "feed", f


def consultar(fuente: tuple[str, str]) -> tuple[list[dict], str | None]:
    """Baja y lee una fuente, con un reintento. Devuelve (noticias, error o None)."""
    origen, url = fuente
    for intento in (1, 2):
        try:
            return leer_rss(bajar(url), origen), None
        except (OSError, ET.ParseError) as e:
            error = f"{dominio(url)}: {e}"
            if intento == 1:
                time.sleep(2)
    return [], error


def cargar(ruta: Path) -> dict:
    if ruta.exists():
        return json.loads(ruta.read_text(encoding="utf-8"))
    return {"actualizado": None, "noticias": []}


def guardar(ruta: Path, datos: dict) -> None:
    limite = (datetime.now(timezone.utc) - timedelta(days=DIAS_HISTORIAL)).strftime("%Y-%m-%dT%H:%M:%SZ")
    datos["noticias"] = sorted((n for n in datos["noticias"] if n["visto"] >= limite),
                               key=lambda n: n["fecha"] or n["visto"], reverse=True)[:MAX_HISTORIAL]
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, ruta)


def incorporar(datos: dict, halladas: list[dict], dias: int, ahora: datetime) -> list[dict]:
    """Agrega a datos las noticias nacionales, recientes y no vistas; las devuelve."""
    vistos = {n["id"] for n in datos["noticias"]}
    corte = (ahora - timedelta(days=dias)).strftime("%Y-%m-%dT%H:%M:%SZ")
    nuevas = []
    for n in halladas:
        if n["id"] in vistos or not es_nacional(n["dominio"]) or (n["fecha"] and n["fecha"] < corte):
            continue
        vistos.add(n["id"])
        nuevas.append({**n, "visto": ahora.strftime("%Y-%m-%dT%H:%M:%SZ")})
    datos["noticias"].extend(nuevas)
    return nuevas


def actualizar(a) -> int:
    datos, ahora = cargar(a.datos), datetime.now(timezone.utc)
    halladas, fallas, ok = [], [], 0
    with cf.ThreadPoolExecutor(4) as ex:
        for noticias, error in ex.map(consultar, fuentes(a.dias)):
            halladas += noticias
            if error:
                fallas.append(error)
            else:
                ok += 1
    if not ok:
        print("ERROR: ninguna fuente respondió.\n" + "\n".join(fallas), file=sys.stderr)
        return 2
    nuevas = incorporar(datos, halladas, a.dias, ahora)
    datos["actualizado"] = ahora.strftime("%Y-%m-%dT%H:%M:%SZ")
    guardar(a.datos, datos)
    print(f"Fuentes: {ok} bien, {len(fallas)} con falla. Resultados: {len(halladas)}. NUEVAS: {len(nuevas)}")
    for f in fallas:
        print("  falla:", f)
    for n in sorted(nuevas, key=lambda n: n["fecha"] or n["visto"], reverse=True):
        print(f"{n['id']}  {n['fecha'] or 'sin fecha'}  {n['medio']}: {n['titulo']}")
    return 0


def agregar(a) -> int:
    if not a.url.startswith(("https://", "http://")):
        print("ERROR: la URL debe empezar con http(s)://", file=sys.stderr)
        return 1
    datos, dom = cargar(a.datos), dominio(a.url)
    n = {"id": clave(dom, a.titulo), "titulo": a.titulo, "medio": a.medio or dom, "dominio": dom,
         "url": a.url, "fecha": fecha_iso(a.fecha), "resumen": a.resumen}
    # La misma nota puede venir con otro título: aquí también se compara la URL.
    if any(x["url"].rstrip("/") == a.url.rstrip("/") for x in datos["noticias"]):
        nuevas = []
    else:
        nuevas = incorporar(datos, [n], a.dias, datetime.now(timezone.utc))
    guardar(a.datos, datos)
    print("agregada " + nuevas[0]["id"] if nuevas else "omitida (repetida, antigua o medio no nacional)")
    return 0


def descartar(a) -> int:
    datos, ids = cargar(a.datos), set(a.ids)
    n = 0
    for x in datos["noticias"]:
        if x["id"] in ids:
            x["descartada"] = True
            n += 1
    guardar(a.datos, datos)
    print(f"{n} descartada(s)")
    return 0 if n == len(ids) else 1


def ver(a) -> int:
    for n in cargar(a.datos)["noticias"]:
        if n["id"] in a.ids:
            print(json.dumps(n, ensure_ascii=False, indent=1))
    return 0


def listar(a) -> int:
    for n in [x for x in cargar(a.datos)["noticias"] if not x.get("descartada")][: a.limite]:
        print(f"{n['id']}  {(n['fecha'] or n['visto'])[:16]}  {n['medio']}: {n['titulo']}\n    {n['url']}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Monitor de noticias sobre Anglo American en medios chilenos")
    p.add_argument("--datos", type=Path, default=DATOS, help="archivo JSON con lo ya registrado")
    s = p.add_subparsers(dest="cmd", required=True)
    c = s.add_parser("actualizar"); c.add_argument("--dias", type=int, default=3); c.set_defaults(f=actualizar)
    c = s.add_parser("agregar"); c.set_defaults(f=agregar)
    c.add_argument("--titulo", required=True); c.add_argument("--url", required=True)
    c.add_argument("--medio", default=""); c.add_argument("--fecha"); c.add_argument("--resumen", default="")
    c.add_argument("--dias", type=int, default=3)
    c = s.add_parser("descartar"); c.add_argument("ids", nargs="+"); c.set_defaults(f=descartar)
    c = s.add_parser("ver"); c.add_argument("ids", nargs="+"); c.set_defaults(f=ver)
    c = s.add_parser("listar"); c.add_argument("--limite", type=int, default=20); c.set_defaults(f=listar)
    a = p.parse_args()
    return a.f(a)


if __name__ == "__main__":
    sys.exit(main())
