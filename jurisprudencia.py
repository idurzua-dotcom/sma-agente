#!/usr/bin/env python3
"""
Buscador de jurisprudencia de los Tribunales Ambientales de Chile (1TA, 2TA, 3TA).

Guarda el TEXTO COMPLETO de las sentencias en una base SQLite local y permite
buscarlas por palabras clave, mostrando extractos con la página del PDF.

    python3 jurisprudencia.py buscar 'humedal elusion'
    python3 jurisprudencia.py buscar '"daño ambiental" acuifero|napa -prescripcion' --tribunal 1TA
    python3 jurisprudencia.py caso "Proyecto inmobiliario que fraccionó su ingreso al SEIA junto a un humedal"
    python3 jurisprudencia.py ver R-10-2020 --tribunal 1TA --texto "legitimacion activa"
    python3 jurisprudencia.py importar carpeta_con_pdfs --tribunal 2TA
    python3 jurisprudencia.py servir              # buscador en http://localhost:8765

Usa la biblioteca estándar de Python (3.9+) y `pdftotext` (poppler) o `pypdf` para leer los PDF.
"""
from __future__ import annotations

import argparse
import csv
import json
import lzma
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import unicodedata
from datetime import date
from pathlib import Path

AQUI = Path(__file__).resolve().parent
SEMILLA = AQUI / "datos" / "jurisprudencia.jsonl.xz"
DB_DEFAULT = os.environ.get("JURIS_DB", str(AQUI / "jurisprudencia.db"))
TRIBUNALES = {
    "1TA": "Primer Tribunal Ambiental (Antofagasta)",
    "2TA": "Segundo Tribunal Ambiental (Santiago)",
    "3TA": "Tercer Tribunal Ambiental (Valdivia)",
}
TIPOS = {"R": "Reclamación", "D": "Demanda por daño ambiental", "S": "Solicitud", "C": "Consulta",
         "DE": "Demanda por daño ambiental", "O": "Otros"}
CAMPOS = ("tribunal", "rol", "documento", "fecha", "caratula", "tipo", "materia", "redactor", "url", "url_pdf")
ES_ROL = re.compile(r"(DE|[RDSCO])-\d+-\d{4}$")

ESQUEMA = """
CREATE TABLE IF NOT EXISTS sentencias(
  id INTEGER PRIMARY KEY, clave TEXT UNIQUE NOT NULL, tribunal TEXT NOT NULL, rol TEXT, documento TEXT, fecha TEXT,
  caratula TEXT, tipo TEXT, materia TEXT, redactor TEXT, url TEXT, url_pdf TEXT,
  procesada INTEGER DEFAULT 1, paginas INTEGER DEFAULT 0, fojas TEXT DEFAULT '[]', texto TEXT NOT NULL DEFAULT '');
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(rol, caratula, materia, redactor, texto,
  content='sentencias', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS s_ai AFTER INSERT ON sentencias BEGIN
  INSERT INTO fts(rowid,rol,caratula,materia,redactor,texto)
  VALUES(new.id,new.rol,new.caratula,new.materia,new.redactor,new.texto); END;
CREATE TRIGGER IF NOT EXISTS s_ad AFTER DELETE ON sentencias BEGIN
  INSERT INTO fts(fts,rowid,rol,caratula,materia,redactor,texto)
  VALUES('delete',old.id,old.rol,old.caratula,old.materia,old.redactor,old.texto); END;
CREATE TRIGGER IF NOT EXISTS s_au AFTER UPDATE ON sentencias BEGIN
  INSERT INTO fts(fts,rowid,rol,caratula,materia,redactor,texto)
  VALUES('delete',old.id,old.rol,old.caratula,old.materia,old.redactor,old.texto);
  INSERT INTO fts(rowid,rol,caratula,materia,redactor,texto)
  VALUES(new.id,new.rol,new.caratula,new.materia,new.redactor,new.texto); END;
"""


class ErrorConsulta(ValueError):
    pass


# --------------------------------------------------------------------------- texto
def _plano(c: str) -> str:
    """Un carácter -> su versión minúscula sin tilde, siempre de largo 1 (conserva posiciones)."""
    b = unicodedata.normalize("NFKD", c)[0].lower()
    return b if len(b) == 1 else c


def norm(s: str | None) -> str:
    s = unicodedata.normalize("NFC", s or "")
    return s.lower() if s.isascii() else "".join(map(_plano, s))


def norm_rol(s: str | None) -> str:
    """'R 10-2020', 'r-010-2020' -> 'R-10-2020'."""
    m = re.search(r"(?<![A-Z])(DE|[RDSCO])[-–_N°º. ]*0*(\d+)\s*[-–_/]\s*(\d{4})(?!\d)", (s or "").upper())
    return f"{m[1]}-{m[2]}-{m[3]}" if m else (s or "").strip()


def limpiar_texto(t: str) -> str:
    t = unicodedata.normalize("NFC", t).replace("\r", "").replace("\x00", "")
    t = re.sub(r"[\u00ad\u200b\ufeff]", "", t)
    t = re.sub(r"(\w)-\n[ \t]*([a-záéíóúñü])", r"\1\2", t)  # palabras cortadas a fin de línea
    t = re.sub(r"[ \t\u00a0]+", " ", t)
    t = re.sub(r"\.(?: ?\.){4,}", " … ", t)  # líneas de puntos de las tablas de contenido
    return re.sub(r" ?\n[ \n]*\n", "\n\n", t)


def texto_pdf(ruta: str | Path) -> str:
    """Texto del PDF, con las páginas separadas por \\f. Vacío si es un escaneo sin OCR."""
    if shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", "-raw", "-enc", "UTF-8", str(ruta), "-"], capture_output=True, timeout=300)
        if r.returncode:
            raise RuntimeError(r.stderr.decode(errors="replace").strip()[:200] or "pdftotext falló")
        paginas = r.stdout.decode("utf-8", errors="replace").split("\f")
        if paginas and not paginas[-1].strip():
            paginas.pop()
    else:
        try:
            from pypdf import PdfReader
        except ImportError:
            sys.exit("Falta un lector de PDF: instala poppler (pdftotext) o ejecuta: pip install pypdf")
        paginas = [p.extract_text() or "" for p in PdfReader(str(ruta)).pages]
    paginas = [limpiar_texto(p) for p in paginas]
    escaneadas = [i for i, p in enumerate(paginas) if letras(p) < 250]
    if escaneadas and shutil.which("tesseract") and shutil.which("pdftoppm"):
        for i in escaneadas:
            leido = ocr(ruta, i + 1)
            if letras(leido) > 2 * letras(paginas[i]):
                paginas[i] += "\n" + leido  # se conserva el timbre de foja
    return "\f".join(paginas)


def ocr(ruta: str | Path, n: int) -> str:
    img = subprocess.run(["pdftoppm", "-r", "200", "-gray", "-f", str(n), "-l", str(n), str(ruta)],
                         capture_output=True, timeout=120).stdout
    if not img:
        return ""
    r = subprocess.run(["tesseract", "-", "-", "-l", "spa"], input=img, capture_output=True, timeout=180,
                       env={**os.environ, "OMP_THREAD_LIMIT": "1"})
    return limpiar_texto(r.stdout.decode("utf-8", errors="replace"))


# timbre de foliación: "Fojas 2358 / dos mil trescientos cincuenta y ocho"
_NUM = (r"(?:un[oa]?|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce|trece|catorce|quince|dieci\w+|veint\w+"
        r"|treinta|cuarenta|cincuenta|sesenta|setenta|ochenta|noventa|cien(?:to)?|\w*cient[oa]s|quinient[oa]s|mil|y)")
_FOJA = re.compile(rf"^[ \t]*fojas?[ \t]+(\d[\d.]*)[ \t]*\n\s*(?:{_NUM}\b\s*)+?(?=\n|\Z)", re.I | re.M)


# en el 2TA va al pie: "doscientos cincuenta y uno 251"
_FOJA_PIE = re.compile(rf"^(?:{_NUM}[ \t]+)+(\d[\d.]*)[ \t]*$", re.I | re.M)
# timbres y encabezados repetidos, que cortarían las frases entre una página y otra
_TIMBRE = re.compile(
    r"^[ \t]*(?:[0-9A-F]{8}-(?:[0-9A-F]{4}-){3}[0-9A-F]{12}|Este documento incorpora una firma electr[óo]nica avanzada\.?"
    r"|Su validez puede ser consultada en .*|con el c[óo]digo de verificaci[óo]n\.?"
    r"|REP[ÚU]BLICA DE CHILE|(?:PRIMER|SEGUNDO|TERCER) TRIBUNAL AMBIENTAL)[ \t]*(?:\n|\Z)", re.M)


def separar_fojas(texto: str) -> tuple[str, list[str]]:
    """Quita los timbres de foliación y entrega la foja de cada página ('' si no tiene)."""
    pags, fojas = [], []
    for p in texto.split("\f"):
        m = _FOJA.search(p) or _FOJA_PIE.search(p)
        fojas.append(m[1].replace(".", "") if m else "")
        pags.append(_TIMBRE.sub("", _FOJA_PIE.sub("", _FOJA.sub("", p))).strip("\n"))
    return "\f".join(pags), fojas if any(fojas) else []


def letras(p: str) -> int:
    return sum(map(str.isalpha, _FOJA_PIE.sub("", _FOJA.sub("", p))))


def texto_archivo(ruta: str, inicio: bytes) -> str:
    if inicio.startswith(b"%PDF"):
        return texto_pdf(ruta)
    if inicio.startswith(b"\xd0\xcf\x11\xe0") and shutil.which("antiword"):
        r = subprocess.run(["antiword", "-w", "0", "-m", "UTF-8.txt", ruta], capture_output=True, timeout=60)
        return limpiar_texto(r.stdout.decode("utf-8", errors="replace"))
    if inicio.startswith((b"\xd0\xcf\x11\xe0", b"PK")):
        return ""  # Word: queda en el índice solo por sus datos
    raise RuntimeError("lo descargado no es un PDF")


# --------------------------------------------------------------------------- consulta
_TOK = re.compile(r'(-?)"([^"]*)"(?:~(\d+))?|(\|)|([^\s|"]+)')


def analizar(consulta: str):
    """-> (grupos, excluidos). Cada grupo es una lista de alternativas (O); entre grupos rige Y.
    Término = (palabras, es_prefijo, cercania|None)."""
    grupos, excl, unir = [], [], False
    for m in _TOK.finditer(consulta or ""):
        neg, frase, cerca, barra, suelta = m.groups()
        if barra:
            unir = bool(grupos)
            continue
        if frase is not None:
            pal, pref = re.findall(r"\w+", norm(frase)), False
        else:
            neg = "-" if suelta.startswith("-") else ""
            pal = re.findall(r"\w+", norm(suelta))
            # palabra suelta: también plurales y derivados (humedal -> humedales)
            pref = len(pal) == 1 and (suelta.endswith("*") or (len(pal[0]) >= 4 and not pal[0].isdigit()))
        if not pal:
            continue
        t = (tuple(pal), pref, int(cerca) if cerca and len(pal) > 1 else None)
        if neg:
            excl.append(t)
        elif unir:
            grupos[-1].append(t)
        else:
            grupos.append([t])
        unir = False
    return grupos, excl


def _fts(t) -> str:
    pal, pref, cerca = t
    if cerca is not None:
        return "NEAR(" + " ".join(f'"{p}"' for p in pal) + f", {cerca})"
    return '"' + " ".join(pal) + '"' + ("*" if pref else "")


def a_fts(consulta: str) -> str:
    grupos, excl = analizar(consulta)
    if not grupos:
        raise ErrorConsulta("Escribe al menos una palabra que deba aparecer (no solo exclusiones).")
    q = " AND ".join("(" + " OR ".join(map(_fts, g)) + ")" for g in grupos)
    return f"({q}) NOT ({' OR '.join(map(_fts, excl))})" if excl else q


def patrones(consulta: str) -> list[re.Pattern]:
    """Una expresión regular por grupo, para ubicar los extractos en el texto normalizado."""
    res = []
    for g in analizar(consulta)[0]:
        alt = []
        for pal, pref, cerca in g:
            if cerca is not None:
                alt += [rf"\b{p}\b" for p in pal]
            else:
                alt.append(r"\b" + r"\W+".join(pal) + (r"\w*" if pref else r"\b"))
        res.append(re.compile("|".join(alt)))
    return res


VACIAS = set("""a al ante bajo con contra cual cuando de del desde donde el ella ellos en entre era es esa ese eso
esta este esto fue ha han hasta la las le les lo los mas me mi muy no nos o para pero por porque que quien se sea
segun ser si sin sobre son su sus tambien tiene tras un una uno unos unas y ya como caso cliente empresa quiero
necesito sentencia sentencias fallo fallos tribunal ambiental ambientales junto cerca respecto parte partes""".split())


def terminos_caso(descripcion: str) -> list[str]:
    vistos = dict.fromkeys(p for p in re.findall(r"\w+", norm(descripcion))
                           if len(p) > 2 and p not in VACIAS and not p.isdigit())
    return list(vistos)


# --------------------------------------------------------------------------- base
def abrir(ruta: str = DB_DEFAULT) -> sqlite3.Connection:
    nueva = not os.path.exists(ruta)
    con = sqlite3.connect(ruta, timeout=60)
    con.row_factory = sqlite3.Row
    con.executescript(ESQUEMA)
    if nueva and ruta == DB_DEFAULT and SEMILLA.exists():
        print("Creando la base local desde " + SEMILLA.name, file=sys.stderr)
        with lzma.open(SEMILLA, "rt", encoding="utf-8") as f:
            for linea in f:
                d = json.loads(linea)
                con.execute(f"INSERT INTO sentencias({','.join(d)}) VALUES({','.join('?' * len(d))})", list(d.values()))
        con.commit()
    return con


def guardar(con, clave: str, texto: str = "", procesada: int = 1, **datos) -> None:
    fila = {k: (datos.get(k) or "") for k in CAMPOS}
    fila["rol"] = norm_rol(fila["rol"])
    texto, fojas = separar_fojas(texto)
    if not fila["tipo"]:
        fila["tipo"] = TIPOS.get(fila["rol"].split("-")[0], "") if ES_ROL.match(fila["rol"]) else ""
    fila["documento"] = fila["documento"] or "Sentencia"
    fila.update(clave=clave, texto=texto, procesada=procesada, fojas=json.dumps(fojas), paginas=texto.count("\f") + 1 if texto.strip() else 0)
    cols = list(fila)
    con.execute(
        f"INSERT INTO sentencias({','.join(cols)}) VALUES({','.join('?' * len(cols))}) "
        f"ON CONFLICT(clave) DO UPDATE SET {','.join(f'{c}=excluded.{c}' for c in cols if c != 'clave')}",
        [fila[c] for c in cols])
    con.commit()


def _filtros(tribunal=None, tipo=None, rol=None, caratula=None, desde=None, hasta=None, redactor=None, documento=None):
    cond, par = [], []
    if tribunal:
        ts = [t.strip().upper() for t in tribunal.split(",") if t.strip()]
        malos = [t for t in ts if t not in TRIBUNALES]
        if malos:
            raise ErrorConsulta(f"Tribunal desconocido: {', '.join(malos)}. Usa 1TA, 2TA o 3TA.")
        cond.append(f"s.tribunal IN ({','.join('?' * len(ts))})")
        par += ts
    if tipo:
        cond.append("norm(s.tipo) LIKE ?")
        par.append(f"%{norm(TIPOS.get(tipo.upper(), tipo))}%")
    if rol:
        cond.append("s.rol = ?")
        par.append(norm_rol(rol))
    for campo, valor in (("caratula", caratula), ("redactor", redactor), ("documento", documento)):
        if valor:
            cond.append(f"norm(s.{campo}) LIKE ?")
            par.append(f"%{norm(valor)}%")
    if desde:
        cond.append("s.fecha >= ?")
        par.append(desde)
    if hasta:
        cond.append("s.fecha <> '' AND substr(s.fecha,1,?) <= ?")
        par += [len(hasta), hasta]
    return cond, par


def extractos(texto: str, pats: list[re.Pattern], maximo=3, ancho=220) -> list[dict]:
    """Mejores pasajes: primero los que reúnen más términos distintos en la misma ventana."""
    plano = norm(texto)
    if len(plano) != len(texto):  # texto no NFC: se normaliza para que calcen las posiciones
        texto = unicodedata.normalize("NFC", texto)
    golpes = sorted((m.start(), m.end(), i) for i, p in enumerate(pats) for m in p.finditer(plano))
    cand, j = [], 0
    for i, (ini, fin, _) in enumerate(golpes):
        j = max(j, i)
        while j + 1 < len(golpes) and golpes[j + 1][1] - ini <= ancho * 2:
            j += 1
        cand.append((-len({g[2] for g in golpes[i:j + 1]}), ini, max(golpes[j][1], fin)))
    elegidos = []
    for _, ini, fin in sorted(cand):
        if all(fin + ancho < a or ini - ancho > b for a, b in elegidos):
            elegidos.append((ini, fin))
            if len(elegidos) >= maximo:
                break
    res = []
    for ini, fin in sorted(elegidos):
        a, b = max(0, ini - ancho // 2), min(len(texto), max(fin, ini + ancho) + ancho // 2)
        while a > 0 and not texto[a - 1].isspace():
            a -= 1
        while b < len(texto) and not texto[b].isspace():
            b += 1
        marcas = [(max(x, a) - a, min(y, b) - a) for x, y, _ in golpes if x < b and y > a]
        # \s -> espacio uno a uno: conserva las posiciones de las marcas
        res.append({"pagina": texto.count("\f", 0, ini) + 1,
                    "texto": re.sub(r"\s", " ", texto[a:b]), "marcas": marcas})
    return res


def buscar(con, consulta="", caso="", orden="relevancia", limite=20, desplazar=0, n_extractos=3, **filtros):
    con.create_function("norm", 1, norm, deterministic=True)
    cond, par = _filtros(**filtros)
    if caso:
        ts = terminos_caso(caso)
        if not ts:
            raise ErrorConsulta("La descripción no tiene palabras útiles para buscar.")
        consulta_pat = " ".join(ts)
        fts = " OR ".join(_fts(((t,), len(t) >= 5, None)) for t in ts)
    else:
        consulta_pat, fts = consulta, a_fts(consulta) if consulta.strip() else None
    desde_sql = "FROM sentencias s"
    if fts:
        desde_sql += " JOIN fts ON fts.rowid = s.id"
        cond.insert(0, "fts MATCH ?")
        par.insert(0, fts)
    if cond:
        desde_sql += " WHERE " + " AND ".join(cond)
    total = con.execute(f"SELECT count(*) {desde_sql}", par).fetchone()[0]
    ordenes = {"relevancia": "bm25(fts, 5, 5, 4, 1, 1)" if fts else "s.fecha DESC",
               "fecha": "s.fecha DESC", "antigua": "s.fecha = '', s.fecha"}
    filas = con.execute(f"SELECT s.* {desde_sql} ORDER BY {ordenes[orden]}, s.id LIMIT ? OFFSET ?",
                        par + [limite if limite else -1, desplazar]).fetchall()
    pats = patrones(consulta_pat) if fts else []
    res = []
    for f in filas:
        d = {k: f[k] for k in ("id", *CAMPOS, "paginas")}
        d["extractos"] = extractos(f["texto"], pats, n_extractos) if pats and n_extractos else []
        citar(f, d["extractos"])
        res.append(d)
    return total, res


def citar(fila, extr: list[dict]) -> list[dict]:
    fojas = json.loads(fila["fojas"] or "[]")
    for e in extr:
        e["foja"] = fojas[e["pagina"] - 1] if e["pagina"] <= len(fojas) else ""
    return extr


def donde(e: dict) -> str:
    return f"p. {e['pagina']}" + (f", fs. {e['foja']}" if e.get("foja") else "")


# --------------------------------------------------------------------------- órdenes
def _marcar(e: dict) -> str:
    t, fin, out = e["texto"], 0, []
    ini_m, fin_m = ("\033[1;33m", "\033[0m") if sys.stdout.isatty() else ("**", "**")
    for a, b in e["marcas"]:
        if a >= fin:
            out += [t[fin:a], ini_m, t[a:b], fin_m]
            fin = b
    return re.sub(r" +", " ", "".join(out) + t[fin:]).strip()


def mostrar(total, res, formato):
    if formato == "json":
        print(json.dumps({"total": total, "sentencias": res}, ensure_ascii=False, indent=1))
    elif formato == "csv":
        w = csv.writer(sys.stdout)
        w.writerow([*CAMPOS, "paginas", "extractos"])
        for r in res:
            w.writerow([r[c] for c in CAMPOS] + [r["paginas"], " // ".join(
                f"[{donde(e)}] {re.sub(' +', ' ', e['texto'])}" for e in r["extractos"])])
    else:
        print(f"{total} sentencias" + (f" (se muestran {len(res)})" if len(res) < total else "") + "\n")
        for r in res:
            print(f"■ {r['tribunal']} · {r['rol'] or 's/rol'} · {r['documento']} · {r['fecha'] or 's/fecha'} · {r['tipo']}")
            for c in ("caratula", "materia"):
                if r[c]:
                    print(f"  {r[c]}")
            for e in r["extractos"]:
                print(f"    {donde(e)}: …{_marcar(e)}…")
            if not r["paginas"]:
                print("    (sin texto: solo se puede buscar por sus datos)")
            print(f"  {r['url_pdf'] or r['url']}\n")


def cmd_buscar(a, con):
    f = {k: getattr(a, k) for k in ("tribunal", "tipo", "rol", "caratula", "redactor", "documento", "desde", "hasta")}
    q = {"caso": a.texto} if a.orden_cmd == "caso" else {"consulta": a.texto or ""}
    total, res = buscar(con, **q, orden=a.orden, limite=a.limite, n_extractos=a.extractos, **f)
    mostrar(total, res, a.formato)


def cmd_indexar(a, con):
    sys.modules.setdefault("jurisprudencia", sys.modules[__name__])
    import juris_fuentes
    ts = [t.strip().upper() for t in a.tribunal.split(",")]
    malos = [t for t in ts if t not in juris_fuentes.FUENTES]
    if malos:
        sys.exit(f"Sin descarga automática para {', '.join(malos)}. Opciones: {', '.join(juris_fuentes.FUENTES)}")
    fallas = juris_fuentes.indexar(con, ts, a.limite, a.rehacer)
    cmd_estado(a, con)
    if fallas:
        sys.exit(f"{fallas} descargas fallaron; vuelve a ejecutar para reintentarlas")


def cmd_ver(a, con):
    cond, par = _filtros(tribunal=a.tribunal, rol=a.rol)
    filas = con.execute(f"SELECT s.* FROM sentencias s WHERE {' AND '.join(cond)} ORDER BY fecha", par).fetchall()
    if not filas:
        sys.exit(f"No está en el índice: {a.rol}")
    for f in filas:
        print(f"=== {f['tribunal']} {f['rol']} · {f['documento']} · {f['fecha']} · {f['caratula']}\n{f['url_pdf'] or f['url']}\n")
        if a.texto:
            for e in citar(f, extractos(f["texto"], patrones(a.texto), 50, 400)):
                print(f"{donde(e)}: …{_marcar(e)}…\n")
        else:
            for n, p in enumerate(f["texto"].split("\f"), 1):
                if not a.pagina or n == a.pagina:
                    print(f"--- página {n} ---\n{p.strip()}\n")


def cmd_importar(a, con):
    rutas = sorted(p for p in Path(a.carpeta).rglob("*") if p.suffix.lower() == ".pdf")
    if not rutas:
        sys.exit(f"No hay archivos PDF en {a.carpeta}")
    ok = vacios = 0
    for p in rutas:
        try:
            t = texto_pdf(p)
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            print(f"  {p.name}: {e}", file=sys.stderr)
            continue
        rol = norm_rol(p.stem)
        if not ES_ROL.match(rol):
            rol = norm_rol(t[:6000])
            rol = rol if ES_ROL.match(rol) else ""
        vacios += not t.strip()
        guardar(con, f"{a.tribunal}:archivo:{p.name}", t, tribunal=a.tribunal, rol=rol,
                fecha=fecha_sentencia(t), caratula=p.stem)
        ok += 1
    print(f"{ok} de {len(rutas)} PDF importados; {vacios} sin texto (escaneados)")


def cmd_estado(a, con):
    print(f"{'':5}{'sentencias':>11}{'con texto':>11}  fechas")
    for t in TRIBUNALES:
        n, c, i, f = con.execute("SELECT count(*), coalesce(sum(paginas>0),0), min(nullif(fecha,'')), max(fecha) "
                                 "FROM sentencias WHERE tribunal=?", (t,)).fetchone()
        print(f"{t:5}{n:>11}{c:>11}  {i or '-'} a {f or '-'}")


MESES = {m: i for i, m in enumerate("enero febrero marzo abril mayo junio julio agosto septiembre octubre "
                                    "noviembre diciembre".split(), 1)} | {"setiembre": 9}
_UNI = {p: i for i, p in enumerate("cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece "
        "catorce quince dieciseis diecisiete dieciocho diecinueve veinte veintiuno veintidos veintitres "
        "veinticuatro veinticinco veintiseis veintisiete veintiocho veintinueve treinta".split())}
_UNI |= {"primero": 1, "un": 1, "treinta y uno": 31, "treinta y un": 31}


def fecha_sentencia(t: str) -> str:
    """Fecha del encabezado ('Santiago, diez de marzo de dos mil veinte'). Vacía si no la reconoce."""
    p = re.sub(r"\s+", " ", norm(t[:15000]))
    m = re.search(r"(?:santiago|antofagasta|valdivia),? (?:a )?((?:\w+ ){1,3}?)de (%s) (?:de|del)(?: ano)? "
                  r"(\d{4}|dos mil(?: \w+)?)" % "|".join(MESES), p)
    if not m:
        return ""
    d, a = m[1].strip(), m[3]
    dia = int(d) if d.isdigit() else _UNI.get(d, 0)
    anio = int(a) if a.isdigit() else 2000 + _UNI.get(a[7:].strip() or "cero", 0)
    return f"{anio}-{MESES[m[2]]:02d}-{dia:02d}" if 1 <= dia <= 31 and 2012 < anio < 2100 else ""


_LATIN = str.maketrans({**dict.fromkeys("“”„″", '"'), **dict.fromkeys("‘’′", "'"), **dict.fromkeys("–—‒−", "-"),
                        "…": "...", "•": "·"})


def cmd_exportar(a, con):
    """web/juris/: indice.json (datos) + texto-N.json (texto por páginas). Y la semilla para sesiones nuevas."""
    destino = AQUI / "web" / "juris"
    destino.mkdir(parents=True, exist_ok=True)
    for viejo in destino.glob("*.json"):
        viejo.unlink()
    filas = con.execute("SELECT * FROM sentencias ORDER BY fecha DESC, clave").fetchall()
    # "Cristian" y "Cristián" son la misma persona: se usa la forma con más tildes
    nombres: dict[str, str] = {}
    for f in filas:
        n = f["redactor"] or ""
        nombres[norm(n)] = max(nombres.get(norm(n), ""), n, key=lambda x: sum(not c.isascii() for c in x))
    trozos, actual, peso, indice = [], [], 0, []
    for i, f in enumerate(filas):
        paginas = [re.sub(r"\s+", " ", p).strip() for p in f["texto"].translate(_LATIN).split("\f")] if f["paginas"] else []
        d = {k: f[k] for k in CAMPOS} | {"n": f["paginas"], "fojas": json.loads(f["fojas"] or "[]")}
        d["redactor"] = nombres[norm(f["redactor"])]
        if not d["caratula"] and paginas:  # 2TA: el inicio del relato hace de descripción
            t = " ".join(paginas[:4])
            m = list(re.finditer(r"(?i)vistos\W+(?=El |La |Los |Las |Que |En |A fs|Con )", t))
            d["inicio"] = t[m[0].end() if m else 0:][:260]
        indice.append(d)
        if paginas:
            linea = json.dumps([i, "\f".join(paginas)], ensure_ascii=False)
            if peso + len(linea) > 6_000_000 and actual:
                trozos.append(actual)
                actual, peso = [], 0
            actual.append(linea)
            peso += len(linea)
    trozos.append(actual)
    for n, t in enumerate(trozos):
        (destino / f"texto-{n}.json").write_text("[\n" + ",\n".join(t) + "\n]\n", encoding="utf-8")
    hoy = date.today().isoformat()
    (destino / "indice.json").write_text(
        json.dumps({"generado": hoy, "trozos": len(trozos)})[:-1] + ', "docs": [\n'
        + ",\n".join(json.dumps({k: v for k, v in d.items() if v}, ensure_ascii=False) for d in indice) + "\n]}\n",
        encoding="utf-8")
    SEMILLA.parent.mkdir(exist_ok=True)
    with lzma.open(SEMILLA, "wt", encoding="utf-8", preset=9) as f:
        for x in filas:
            f.write(json.dumps({k: x[k] for k in x.keys() if k != "id"}, ensure_ascii=False) + "\n")
    mb = sum(p.stat().st_size for p in destino.iterdir()) / 1e6
    print(f"{len(filas)} documentos en {destino} ({mb:.1f} MB); semilla de {SEMILLA.stat().st_size / 1e6:.1f} MB")


def cmd_servir(a, con):
    if not (AQUI / "web" / "juris" / "indice.json").exists():
        cmd_exportar(a, con)
    from functools import partial
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    print(f"Buscador en http://localhost:{a.puerto}/jurisprudencia.html (Ctrl+C para cerrar)")
    try:
        ThreadingHTTPServer(("127.0.0.1", a.puerto),
                            partial(SimpleHTTPRequestHandler, directory=str(AQUI / "web"))).serve_forever()
    except KeyboardInterrupt:
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description="Buscador de jurisprudencia de los Tribunales Ambientales de Chile")
    ap.add_argument("--db", default=DB_DEFAULT)
    sub = ap.add_subparsers(dest="orden_cmd", required=True)
    for nombre, ayuda in (("buscar", "por palabras clave"), ("caso", "por descripción libre, ordena por parecido")):
        p = sub.add_parser(nombre, help=ayuda)
        p.add_argument("texto", nargs="?" if nombre == "buscar" else None, default="")
        p.add_argument("--tribunal", help="1TA, 2TA, 3TA (coma para varios)")
        p.add_argument("--tipo", help="R, D, S o texto (reclamación, demanda...)")
        p.add_argument("--rol")
        p.add_argument("--caratula", help="nombre de alguna de las partes")
        p.add_argument("--redactor", help="ministro o ministra que redactó")
        p.add_argument("--documento", help="sentencia, casación, reemplazo, síntesis, inadmisibilidad, conciliación...")
        p.add_argument("--desde", help="AAAA-MM-DD o AAAA")
        p.add_argument("--hasta", help="AAAA-MM-DD o AAAA")
        p.add_argument("--orden", choices=("relevancia", "fecha", "antigua"), default="relevancia")
        p.add_argument("--limite", type=int, default=20, help="0 = todas")
        p.add_argument("--extractos", type=int, default=3, help="pasajes por sentencia")
        p.add_argument("--formato", choices=("texto", "csv", "json"), default="texto")
        p.set_defaults(f=cmd_buscar)
    p = sub.add_parser("indexar", help="descarga las sentencias nuevas desde los tribunales")
    p.add_argument("--tribunal", default="1TA,2TA,3TA")
    p.add_argument("--limite", type=int, default=0, help="máximo por tribunal (para probar)")
    p.add_argument("--rehacer", action="store_true", help="vuelve a descargar todo")
    p.set_defaults(f=cmd_indexar)
    p = sub.add_parser("ver", help="texto de una sentencia")
    p.add_argument("rol")
    p.add_argument("--tribunal")
    p.add_argument("--pagina", type=int)
    p.add_argument("--texto", help="muestra solo los pasajes con estas palabras")
    p.set_defaults(f=cmd_ver)
    p = sub.add_parser("importar", help="agrega los PDF de una carpeta")
    p.add_argument("carpeta")
    p.add_argument("--tribunal", required=True, choices=TRIBUNALES, type=str.upper)
    p.set_defaults(f=cmd_importar)
    p = sub.add_parser("estado", help="qué hay en el índice")
    p.set_defaults(f=cmd_estado)
    p = sub.add_parser("exportar", help="genera los datos del buscador web y la semilla")
    p.set_defaults(f=cmd_exportar)
    p = sub.add_parser("servir", help="abre el buscador web en este computador")
    p.add_argument("--puerto", type=int, default=8765)
    p.set_defaults(f=cmd_servir)
    a = ap.parse_args(argv)
    try:
        a.f(a, abrir(a.db))
    except ErrorConsulta as e:
        sys.exit(str(e))
    except BrokenPipeError:
        sys.stderr.close()


if __name__ == "__main__":
    main()
