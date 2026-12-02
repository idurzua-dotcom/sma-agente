#!/usr/bin/env python3
"""
Agente de búsqueda de procedimientos sancionatorios de la SMA (SNIFA)
filtrando por HECHO INFRACCIONAL.

SNIFA (https://snifa.sma.gob.cl/Sancionatorio) solo permite filtrar por nombre,
categoría, región, comuna y N° de expediente. Los hechos infraccionales están en
la ficha de cada expediente (pestaña "Hechos considerados" y "Sanciones").
Este programa descarga esas fichas a una base SQLite local y permite filtrar
por texto del hecho, instrumento infringido, letra del Art. 35 LOSMA,
clasificación del Art. 36, sanción, multa, etc.

Solo usa la biblioteca estándar de Python (3.9+).

Uso rápido:
    python3 snifa.py indexar                      # descarga todo (~20-40 min la 1ª vez)
    python3 snifa.py buscar --hecho "ruido nocturno" --clasificacion leves
    python3 snifa.py buscar --hecho "áridos" --infraccion b --region "los lagos" --formato csv > aridos.csv
    python3 snifa.py en-vivo --categoria Minería --hecho "elusión"   # sin índice previo
    python3 snifa.py ficha D-244-2026
    python3 snifa.py valores infraccion           # lista valores posibles de un campo
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import html
import json
import os
import re
import sqlite3
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from html.parser import HTMLParser

BASE = "https://snifa.sma.gob.cl"
DB_DEFAULT = os.environ.get(
    "SNIFA_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "snifa.db")
)
UA = "Mozilla/5.0 (compatible; snifa-busqueda/1.0)"

CATEGORIAS = {
    "agroindustrias": 6, "alumbrado": 20, "energia": 10, "equipamiento": 11,
    "etca": 19, "etfa": 14, "forestal": 7, "infraestructura de transporte": 4,
    "infraestructura hidraulica": 2, "infraestructura portuaria": 5,
    "instalacion fabril": 1, "mineria": 9, "monitoreo de calidad ambiental": 18,
    "otras categorias": 15, "pesca y acuicultura": 8, "saneamiento ambiental": 3,
    "transportes y almacenajes": 13, "vivienda e inmobiliarios": 12,
}
REGIONES = {
    "arica y parinacota": 1, "tarapaca": 2, "antofagasta": 3, "atacama": 4,
    "coquimbo": 5, "valparaiso": 6, "metropolitana": 7, "o'higgins": 8,
    "maule": 9, "nuble": 17, "biobio": 10, "araucania": 11, "los rios": 12,
    "los lagos": 13, "aysen": 14, "magallanes": 15, "interregional": 16,
}


# --------------------------------------------------------------------------- utilidades
def norm(s: str | None) -> str:
    """minúsculas, sin tildes, espacios colapsados (para comparar)."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).strip().lower()


def limpiar(fragmento_html: str) -> str:
    t = re.sub(r"<br\s*/?>", "\n", fragmento_html or "", flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = html.unescape(t)
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    t = re.sub(r"\s*\n\s*", "\n", t)
    return t.strip()


def fecha_iso(d: str | None) -> str | None:
    if not d:
        return None
    try:
        return datetime.strptime(d.strip(), "%d-%m-%Y").date().isoformat()
    except ValueError:
        return None


def resolver(nombre: str | None, tabla: dict, tipo: str) -> str:
    if not nombre:
        return ""
    if str(nombre).isdigit():
        return str(nombre)
    n = norm(nombre).replace("region de ", "").replace("region del ", "").replace("region ", "")
    hits = [v for k, v in tabla.items() if n in k or k in n]
    if not hits:
        sys.exit(f"{tipo} desconocida: {nombre!r}. Opciones: {', '.join(tabla)}")
    return str(hits[0])


_lock = threading.Lock()
_ultimo = [0.0]
PAUSA = [0.3]  # segundos mínimos entre peticiones (configurable con --pausa)


def http(path: str, data: dict | None = None, intentos: int = 4) -> str:
    """GET/POST con reintentos y una pausa mínima global entre peticiones."""
    url = BASE + path
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    for i in range(intentos):
        with _lock:
            espera = _ultimo[0] + PAUSA[0] - time.time()
            if espera > 0:
                time.sleep(espera)
            _ultimo[0] = time.time()
        try:
            req = urllib.request.Request(url, data=body, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if i == intentos - 1:
                raise
            time.sleep(2 * (i + 1))
            print(f"  reintento {i + 1} {path}: {e}", file=sys.stderr)
    raise RuntimeError("inalcanzable")


# --------------------------------------------------------------------------- SNIFA
def listar_expedientes(nombre="", categoria="", regiones="", comunas="", expediente="",
                       pagina=200, progreso=True):
    """Itera filas del buscador de SNIFA (endpoint JSON del DataTable)."""
    start, total = 0, None
    while total is None or start < total:
        raw = http("/Sancionatorio/ObtenerResultadosGrid", {
            "draw": 1, "start": start, "length": pagina,
            "nombre": nombre, "expediente": expediente, "categoria": categoria,
            "ddlRegion": regiones, "ddlComuna": comunas,
        })
        d = json.loads(raw)
        total = d.get("recordsFiltered", 0)
        filas = d.get("data", [])
        if progreso:
            print(f"  listado: {min(start + len(filas), total)}/{total}", file=sys.stderr)
        if not filas:
            break
        for f in filas:
            m = re.search(r"/Sancionatorio/Ficha/(\d+)", f[7])
            if not m:
                continue
            yield {
                "id": int(m.group(1)),
                "expediente": limpiar(f[1]),
                "unidad_fiscalizable": " | ".join(limpiar(x) for x in re.findall(r"<li>(.*?)</li>", f[2])) or limpiar(f[2]),
                "titular": " | ".join(limpiar(x) for x in re.findall(r"<li>(.*?)</li>", f[3])) or limpiar(f[3]),
                "categoria": " | ".join(sorted({limpiar(x) for x in re.findall(r"<li>(.*?)</li>", f[4])})) or limpiar(f[4]),
                "region": " | ".join(sorted({limpiar(x) for x in re.findall(r"<li>(.*?)</li>", f[5])})) or limpiar(f[5]),
                "estado": limpiar(f[6]),
            }
        start += len(filas)


class _Tablas(HTMLParser):
    """Extrae las tablas de cada pestaña (div.tab-pane) usando los atributos data-label."""

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.tabs: dict[str, list[dict]] = {}
        self._tab = None
        self._div_depth = 0
        self._tab_depth = None
        self._fila = None
        self._celda = None
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "div":
            self._div_depth += 1
            if "tab-pane" in (a.get("class") or "") and a.get("id"):
                self._tab, self._tab_depth = a["id"], self._div_depth
                self.tabs.setdefault(self._tab, [])
        if not self._tab:
            return
        if tag == "tr":
            self._fila = {}
        elif tag == "td" and self._fila is not None:
            self._celda = a.get("data-label") or f"col{len(self._fila)}"
            self._buf = []
        elif self._celda is not None:
            if tag == "br":
                self._buf.append("\n")
            elif tag == "a" and a.get("href"):
                self._fila.setdefault("_links", []).append(a["href"])

    def handle_endtag(self, tag):
        if tag == "div":
            if self._tab and self._div_depth == self._tab_depth:
                self._tab = None
            self._div_depth -= 1
        elif tag == "td" and self._celda is not None:
            self._fila[self._celda] = limpiar("".join(self._buf))
            self._celda = None
        elif tag == "tr" and self._fila is not None:
            if any(k != "_links" for k in self._fila) and self._tab:
                self.tabs[self._tab].append(self._fila)
            self._fila = None

    def handle_data(self, data):
        if self._celda is not None:
            self._buf.append(data)

    def handle_entityref(self, name):
        self.handle_data(f"&{name};")

    def handle_charref(self, name):
        self.handle_data(f"&#{name};")


def _campo(h: str, etiqueta: str) -> str | None:
    m = re.search(etiqueta + r"\s*:?\s*</b>\s*<i>(.*?)</i>", h, re.S)
    return limpiar(m.group(1)) if m else None


def _una_linea(t: str | None) -> str:
    return re.sub(r"\s+", " ", t or "").strip()


def _clasif(txt: str) -> tuple[str, str]:
    partes = (txt or "").split("\n", 1)
    return partes[0].strip(), (partes[1].strip() if len(partes) > 1 else "")


def obtener_ficha(ficha_id: int) -> dict:
    h = http(f"/Sancionatorio/Ficha/{ficha_id}")
    m = re.search(r"<h3>\s*Expediente:\s*(.*?)</h3>", h, re.S)
    p = _Tablas()
    p.feed(h)
    tabs = p.tabs

    hechos = []
    for r in tabs.get("instrumentos-considerados", []):
        cl, cl_det = _clasif(r.get("Clasificación (Art. 36 LOSMA)", ""))
        hechos.append({
            "n": r.get("#"), "hecho": _una_linea(r.get("Hecho")),
            "instrumento": _una_linea(r.get("Instrumento Infringido", "").replace("Link Detalle", "")),
            "infraccion": _una_linea(r.get("Infracción (Art.35 LOSMA)")),
            "clasificacion": cl, "clasificacion_detalle": _una_linea(cl_det),
            "sancion": None, "multa_uta": None,
        })
    # La pestaña "Sanciones" repite los hechos y agrega sanción y multa por hecho.
    for r in tabs.get("sanciones", []):
        if "Hecho" not in r:
            continue
        cl, cl_det = _clasif(r.get("Clasificación (Art. 36 LOSMA)", ""))
        multa = r.get("Multa", "").strip()
        # en la tabla por hecho SNIFA usa punto decimal ("2911.64"); si viniera coma, es "1.234,5"
        if "," in multa:
            multa = multa.replace(".", "").replace(",", ".")
        try:
            multa_n = float(multa) if multa else None
        except ValueError:
            multa_n = None
        destino = next((x for x in hechos if norm(x["hecho"]) == norm(r.get("Hecho"))), None)
        if destino is None:
            destino = {"n": r.get("#"), "hecho": _una_linea(r.get("Hecho")),
                       "instrumento": _una_linea(r.get("Instrumento Infringido", "").replace("Link Detalle", "")),
                       "infraccion": _una_linea(r.get("Infracción (Art.35 LOSMA)")),
                       "clasificacion": cl, "clasificacion_detalle": _una_linea(cl_det)}
            hechos.append(destino)
        destino["sancion"] = r.get("Sanción")
        destino["multa_uta"] = multa_n

    docs = [{"nombre": r.get("Nombre Documento"), "tipo": r.get("Tipo Documento"),
             "fecha": fecha_iso(r.get("Fecha")),
             "url": BASE + r["_links"][0] if r.get("_links") and r["_links"][0].startswith("/") else (r.get("_links") or [None])[0]}
            for r in tabs.get("documentos", [])]
    multa_total = _campo(h, "Multa")
    return {
        "id": ficha_id,
        "expediente": limpiar(m.group(1)) if m else None,
        "fecha_inicio": fecha_iso(_campo(h, "Fecha Inicio")),
        "fecha_termino": fecha_iso(_campo(h, "Fecha Término")),
        "estado": _campo(h, "Estado"),
        "multa_total": multa_total,
        "hechos": hechos,
        "documentos": docs,
        "fiscalizaciones": [r.get("Expediente de fiscalización") for r in tabs.get("fiscalizaciones-asociadas", [])
                            if r.get("Expediente de fiscalización")],
    }


# --------------------------------------------------------------------------- base de datos
ESQUEMA = """
CREATE TABLE IF NOT EXISTS expedientes(
  id INTEGER PRIMARY KEY, expediente TEXT, unidad_fiscalizable TEXT, titular TEXT,
  categoria TEXT, region TEXT, estado TEXT, fecha_inicio TEXT, fecha_termino TEXT,
  multa_total TEXT, fiscalizaciones TEXT, documentos TEXT, actualizado TEXT);
CREATE TABLE IF NOT EXISTS hechos(
  expediente_id INTEGER, n TEXT, hecho TEXT, instrumento TEXT, infraccion TEXT,
  clasificacion TEXT, clasificacion_detalle TEXT, sancion TEXT, multa_uta REAL,
  hecho_norm TEXT, instrumento_norm TEXT, infraccion_norm TEXT);
CREATE INDEX IF NOT EXISTS ix_hechos_exp ON hechos(expediente_id);
"""


def conectar(ruta: str) -> sqlite3.Connection:
    con = sqlite3.connect(ruta)
    con.executescript(ESQUEMA)
    con.create_function("norm", 1, norm, deterministic=True)
    return con


DATOS_WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "snifa-datos.json")


def importar_web(con: sqlite3.Connection, ruta: str = DATOS_WEB) -> int:
    """Siembra una base vacía con el JSON del buscador web (web/snifa-datos.json).
    Así 'indexar' solo baja lo nuevo o abierto en vez de las ~3.600 fichas."""
    with open(ruta, encoding="utf-8") as f:
        d = json.load(f)
    clas = ["Leves", "Graves", "Gravísimas"]
    for e in d["exp"]:
        eid, rol, fi, ft, est, tit, uf, cat, reg, mt = e
        con.execute("INSERT OR REPLACE INTO expedientes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (eid, rol, uf, tit, cat, reg, est, fi, ft, mt, "[]", "[]", d.get("generado")))
    for h in d["h"]:
        ei, n, hecho, ins, inf, c, san, multa = h
        ins, inf, san = d["ins"][ins], d["inf"][inf], d["san"][san] or None
        con.execute("INSERT INTO hechos VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (d["exp"][ei][0], n, hecho, ins, inf, clas[c] if c >= 0 else "", None, san, multa,
                     norm(hecho), norm(ins), norm(inf)))
    con.commit()
    return len(d["exp"])


def guardar(con: sqlite3.Connection, fila: dict, ficha: dict):
    con.execute("""INSERT OR REPLACE INTO expedientes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
        fila["id"], ficha.get("expediente") or fila["expediente"], fila["unidad_fiscalizable"],
        fila["titular"], fila["categoria"], fila["region"], ficha.get("estado") or fila["estado"],
        ficha.get("fecha_inicio"), ficha.get("fecha_termino"), ficha.get("multa_total"),
        json.dumps(ficha.get("fiscalizaciones", []), ensure_ascii=False),
        json.dumps(ficha.get("documentos", []), ensure_ascii=False),
        datetime.now().isoformat(timespec="seconds")))
    con.execute("DELETE FROM hechos WHERE expediente_id=?", (fila["id"],))
    con.executemany("INSERT INTO hechos VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", [
        (fila["id"], h.get("n"), h["hecho"], h["instrumento"], h["infraccion"], h["clasificacion"],
         h.get("clasificacion_detalle"), h.get("sancion"), h.get("multa_uta"),
         norm(h["hecho"]), norm(h["instrumento"]), norm(h["infraccion"]))
        for h in ficha["hechos"]])


def indexar(con, filas, hilos=3, refrescar=False, pausa=None):
    filas = list(filas)
    existentes = dict(con.execute("SELECT id, estado FROM expedientes"))
    pendientes = []
    for f in filas:
        prev = existentes.get(f["id"])
        # se vuelve a bajar si no existe, si cambió el estado o si sigue abierto
        if refrescar or prev is None or prev != f["estado"] or not f["estado"].startswith("Terminado"):
            pendientes.append(f)
    print(f"  fichas a descargar: {len(pendientes)} (de {len(filas)})", file=sys.stderr)
    if pausa is not None:
        PAUSA[0] = pausa
    hecho = 0
    errores = []
    with cf.ThreadPoolExecutor(max_workers=hilos) as ex:
        futs = {ex.submit(obtener_ficha, f["id"]): f for f in pendientes}
        for fut in cf.as_completed(futs):
            f = futs[fut]
            try:
                guardar(con, f, fut.result())
            except Exception as e:  # noqa: BLE001
                errores.append((f["expediente"], str(e)))
            hecho += 1
            if hecho % 25 == 0 or hecho == len(pendientes):
                con.commit()
                print(f"  fichas: {hecho}/{len(pendientes)}", file=sys.stderr)
    con.commit()
    for e in errores:
        print(f"  ERROR {e[0]}: {e[1]}", file=sys.stderr)
    return filas


# --------------------------------------------------------------------------- búsqueda
def _terminos(expr: str) -> list[list[str]]:
    """'ruido|sonoro nocturno' -> [['ruido','sonoro'], ['nocturno']]  (AND de OR).
    Frases entre comillas: '"produccion maxima"|sobreprodu' -> [['produccion maxima','sobreprodu']]"""
    unidad = r'(?:"[^"]+"|[^\s|"]+)'
    grupos = []
    for tok in re.findall(unidad + r'(?:\s*\|\s*' + unidad + r')*', expr or ""):
        alts = [norm(a.strip('"')) for a in re.findall(unidad, tok)]
        alts = [x for x in alts if x]
        if alts:
            grupos.append(alts)
    return grupos


def buscar(con, a) -> list[dict]:
    where, params = [], []

    def texto(col, expr, negar=False):
        for alts in _terminos(expr):
            cond = " OR ".join([f"{col} LIKE ?"] * len(alts))
            where.append(f"{'NOT ' if negar else ''}({cond})")
            params.extend(f"%{x}%" for x in alts)

    texto("h.hecho_norm", a.hecho)
    texto("h.hecho_norm", a.excluir, negar=True)
    texto("h.instrumento_norm", a.instrumento)
    if a.texto:  # en cualquier campo del hecho
        for alts in _terminos(a.texto):
            cond = " OR ".join(["(h.hecho_norm||' '||h.instrumento_norm||' '||h.infraccion_norm) LIKE ?"] * len(alts))
            where.append(f"({cond})")
            params.extend(f"%{x}%" for x in alts)
    if a.infraccion:
        letras = [x.strip().lower().rstrip(")") for x in a.infraccion.split(",")]
        # "a" = letra a) del Art. 35 LOSMA ; "rep:a" = letra a) de infracciones Ley REP
        patrones = [f"[ley rep] {x[4:]})%" if x.startswith("rep:") else f"{x})%" for x in letras]
        if all(len(x.replace("rep:", "")) == 1 for x in letras):
            where.append("(" + " OR ".join(["h.infraccion_norm LIKE ?"] * len(patrones)) + ")")
            params.extend(patrones)
        else:
            texto("h.infraccion_norm", a.infraccion)
    if a.clasificacion:
        cl = [norm(x) for x in a.clasificacion.split(",")]
        where.append("(" + " OR ".join(["norm(h.clasificacion) LIKE ?"] * len(cl)) + ")")
        params.extend(f"{x[:5]}%" for x in cl)  # leve/grave/gravis
        if any(x.startswith("grave") and not x.startswith("gravis") for x in cl) and not any(x.startswith("gravis") for x in cl):
            where.append("norm(h.clasificacion) NOT LIKE 'gravis%'")
    for col, val in (("e.categoria", a.categoria), ("e.region", a.region), ("e.estado", a.estado),
                     ("e.expediente", a.expediente)):
        if val:
            alts = [norm(x) for x in val.split(",")]
            where.append("(" + " OR ".join([f"norm({col}) LIKE ?"] * len(alts)) + ")")
            params.extend(f"%{x}%" for x in alts)
    if a.titular:
        texto("norm(e.titular||' '||e.unidad_fiscalizable)", a.titular)
    if a.desde:
        where.append("e.fecha_inicio >= ?"); params.append(a.desde)
    if a.hasta:
        where.append("e.fecha_inicio <= ?"); params.append(a.hasta)
    if a.con_multa:
        where.append("h.multa_uta > 0")
    if a.multa_min is not None:
        where.append("h.multa_uta >= ?"); params.append(a.multa_min)

    sql = f"""SELECT e.*, h.n, h.hecho, h.instrumento, h.infraccion, h.clasificacion, h.sancion, h.multa_uta
              FROM hechos h JOIN expedientes e ON e.id = h.expediente_id
              {'WHERE ' + ' AND '.join(where) if where else ''}
              ORDER BY e.fecha_inicio DESC, e.expediente, CAST(h.n AS INTEGER)"""
    con.row_factory = sqlite3.Row
    filas = [dict(r) for r in con.execute(sql, params)]
    con.row_factory = None
    for f in filas:
        f["url"] = f"{BASE}/Sancionatorio/Ficha/{f['id']}"
    return filas


COLS = ["expediente", "fecha_inicio", "estado", "titular", "unidad_fiscalizable", "categoria", "region",
        "n", "hecho", "instrumento", "infraccion", "clasificacion", "sancion", "multa_uta", "url"]


def imprimir(filas, formato, agrupar, limite):
    if formato == "json":
        json.dump(filas[:limite] if limite else filas, sys.stdout, ensure_ascii=False, indent=2, default=str)
        print()
        return
    if formato == "csv":
        w = csv.DictWriter(sys.stdout, fieldnames=COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(filas[:limite] if limite else filas)
        return
    exps = {}
    for f in filas:
        exps.setdefault(f["id"], []).append(f)
    print(f"\n{len(filas)} hechos en {len(exps)} expedientes\n")
    for i, (eid, hs) in enumerate(exps.items()):
        if limite and i >= limite:
            print(f"... ({len(exps) - limite} expedientes más; use --limite 0 o --formato csv)")
            break
        e = hs[0]
        print(f"■ {e['expediente']}  [{e['estado']}]  inicio {e['fecha_inicio'] or '?'}")
        print(f"  {e['titular']} — {e['unidad_fiscalizable']}")
        print(f"  {e['categoria']} · {e['region']} · {e['url']}")
        if agrupar:
            print()
            continue
        for h in hs:
            hecho = re.sub(r"\s+", " ", h["hecho"])
            print(f"   {h['n']}. {hecho[:400]}{'…' if len(hecho) > 400 else ''}")
            inf = re.sub(r"\s+", " ", h["infraccion"] or "")
            extra = f" · {h['sancion']}" if h.get("sancion") else ""
            extra += f" · {h['multa_uta']:g} UTA" if h.get("multa_uta") else ""
            print(f"      Instr.: {h['instrumento'] or '-'} | Art.35 {inf[:90]} | {h['clasificacion'] or '-'}{extra}")
        print()


# --------------------------------------------------------------------------- CLI
def filtros_busqueda(p):
    g = p.add_argument_group("filtros por hecho infraccional")
    g.add_argument("--hecho", help="palabras que deben aparecer en la descripción del hecho. "
                   "Espacio = Y, '|' = O, comillas dobles = frase. "
                   "Ej: 'ruido|sonora nocturno' o '\"produccion maxima\"|sobreprodu'")
    g.add_argument("--excluir", help="palabras que NO deben aparecer en el hecho")
    g.add_argument("--texto", help="busca en hecho + instrumento + infracción")
    g.add_argument("--instrumento", help="instrumento infringido (ej: 'RCA 123/2015', 'DS 38', 'elusión', 'NE:38/2011')")
    g.add_argument("--infraccion", help="letra(s) del Art. 35 LOSMA separadas por coma (ej: a,h); 'rep:a' para Ley REP; o texto")
    g.add_argument("--clasificacion", help="leves, graves, gravísimas (coma para varias)")
    g.add_argument("--con-multa", action="store_true", help="solo hechos sancionados con multa")
    g.add_argument("--multa-min", type=float, help="multa mínima por hecho (UTA)")
    g2 = p.add_argument_group("filtros por expediente")
    g2.add_argument("--categoria"); g2.add_argument("--region"); g2.add_argument("--estado")
    g2.add_argument("--titular", help="titular o unidad fiscalizable")
    g2.add_argument("--expediente", help="rol, ej: D-244-2026")
    g2.add_argument("--desde", help="fecha inicio >= AAAA-MM-DD"); g2.add_argument("--hasta")
    g3 = p.add_argument_group("salida")
    g3.add_argument("--formato", choices=["texto", "csv", "json"], default="texto")
    g3.add_argument("--solo-expedientes", action="store_true", help="no listar cada hecho")
    g3.add_argument("--limite", type=int, default=30, help="máx. expedientes a mostrar en modo texto (0 = todos)")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=DB_DEFAULT, help=f"ruta de la base local (por defecto {DB_DEFAULT})")
    sub = ap.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("indexar", help="descarga/actualiza el índice local de expedientes y hechos")
    pi.add_argument("--categoria"); pi.add_argument("--region"); pi.add_argument("--nombre", default="")
    pi.add_argument("--hilos", type=int, default=3); pi.add_argument("--pausa", type=float, default=0.3)
    pi.add_argument("--refrescar", action="store_true", help="vuelve a bajar todas las fichas")

    pb = sub.add_parser("buscar", help="filtra el índice local")
    filtros_busqueda(pb)

    pv = sub.add_parser("en-vivo", help="consulta SNIFA directamente (filtros básicos) y filtra los hechos; guarda en el índice")
    pv.add_argument("--nombre", default="", help="nombre de UF o titular (filtro de SNIFA)")
    pv.add_argument("--hilos", type=int, default=3)
    filtros_busqueda(pv)

    pf = sub.add_parser("ficha", help="muestra un expediente completo (rol o id)")
    pf.add_argument("ref")

    pval = sub.add_parser("valores", help="valores distintos de un campo con conteos")
    pval.add_argument("campo", choices=["infraccion", "clasificacion", "instrumento", "categoria", "region", "estado", "sancion"])
    pval.add_argument("--top", type=int, default=40)

    sub.add_parser("estado", help="resumen del índice local")

    a = ap.parse_args(argv)
    con = conectar(a.db)
    if (con.execute("SELECT COUNT(*) FROM expedientes").fetchone()[0] == 0
            and os.path.exists(DATOS_WEB) and not getattr(a, "refrescar", False)):
        n = importar_web(con)
        print(f"Base local creada desde web/snifa-datos.json ({n} expedientes).", file=sys.stderr)

    if a.cmd == "indexar":
        filas = listar_expedientes(a.nombre, resolver(a.categoria, CATEGORIAS, "Categoría"),
                                   resolver(a.region, REGIONES, "Región"))
        indexar(con, filas, a.hilos, a.refrescar, a.pausa)
        cmd_estado(con)

    elif a.cmd == "en-vivo":
        cat = resolver(a.categoria, CATEGORIAS, "Categoría") if a.categoria else ""
        reg = resolver(a.region, REGIONES, "Región") if a.region else ""
        if not (a.nombre or cat or reg or a.expediente):
            sys.exit("en-vivo requiere al menos --nombre, --categoria, --region o --expediente "
                     "(para todo el universo use 'indexar' y luego 'buscar').")
        filas = indexar(con, listar_expedientes(a.nombre, cat, reg, "", a.expediente or ""), a.hilos)
        ids = {f["id"] for f in filas}
        res = [r for r in buscar(con, a) if r["id"] in ids]
        imprimir(res, a.formato, a.solo_expedientes, a.limite)

    elif a.cmd == "buscar":
        n = con.execute("SELECT COUNT(*) FROM expedientes").fetchone()[0]
        if n == 0:
            sys.exit("El índice está vacío. Ejecute primero:  python3 snifa.py indexar   (o use 'en-vivo').")
        imprimir(buscar(con, a), a.formato, a.solo_expedientes, a.limite)

    elif a.cmd == "ficha":
        ref = a.ref.strip()
        fid = int(ref) if ref.isdigit() else None
        if fid is None:
            r = con.execute("SELECT id FROM expedientes WHERE upper(expediente)=upper(?)", (ref,)).fetchone()
            if r:
                fid = r[0]
            else:
                fs = list(listar_expedientes(expediente=ref, progreso=False))
                if not fs:
                    sys.exit(f"No se encontró {ref}")
                fid = fs[0]["id"]
        print(json.dumps(obtener_ficha(fid), ensure_ascii=False, indent=2))

    elif a.cmd == "valores":
        col = {"infraccion": "h.infraccion", "clasificacion": "h.clasificacion", "instrumento": "h.instrumento",
               "sancion": "h.sancion", "categoria": "e.categoria", "region": "e.region", "estado": "e.estado"}[a.campo]
        sql = (f"SELECT substr({col},1,140) v, COUNT(*) c FROM hechos h JOIN expedientes e ON e.id=h.expediente_id "
               f"GROUP BY v ORDER BY c DESC LIMIT ?")
        for v, c in con.execute(sql, (a.top,)):
            print(f"{c:6d}  {re.sub(chr(10), ' ', v or '(vacío)')}")

    elif a.cmd == "estado":
        cmd_estado(con)


def cmd_estado(con):
    ne = con.execute("SELECT COUNT(*) FROM expedientes").fetchone()[0]
    nh = con.execute("SELECT COUNT(*) FROM hechos").fetchone()[0]
    ult = con.execute("SELECT MAX(actualizado) FROM expedientes").fetchone()[0]
    print(f"Índice: {ne} expedientes, {nh} hechos infraccionales. Última actualización: {ult}", file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nInterrumpido (lo ya descargado queda guardado; puede retomar con 'indexar').")
    except BrokenPipeError:
        pass
