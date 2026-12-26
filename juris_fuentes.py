"""Conectores: listan las sentencias que publica cada tribunal y descargan sus PDF.

Cada `listar_*` entrega dicts con los campos de jurisprudencia.CAMPOS + `clave`.
"""
from __future__ import annotations

import html
import json
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime

import jurisprudencia as j

UA = "Mozilla/5.0 (compatible; juris-busqueda/1.0)"
PAUSA = 0.5  # segundos mínimos entre peticiones a un mismo tribunal
_candados = {t: threading.Lock() for t in j.TRIBUNALES}
_ultimo = dict.fromkeys(j.TRIBUNALES, 0.0)


def bajar(url: str, trib: str, intentos: int = 3) -> bytes:
    url = urllib.parse.quote(url, safe=":/?&=%#,;+@()'~!$*")
    for i in range(intentos):
        with _candados[trib]:
            time.sleep(max(0, _ultimo[trib] + PAUSA - time.time()))
            _ultimo[trib] = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=180) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (403, 404, 410) or i == intentos - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if i == intentos - 1:
                raise
        time.sleep(4 * (i + 1))
    raise RuntimeError("inalcanzable")


def plano(x: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x))).strip()


# --------------------------------------------------------------------------- 1TA
WS1 = "https://www.portaljudicial1ta.cl/sgc-ws/rest"


def _ws1(ruta: str, **par):
    d = json.loads(bajar(f"{WS1}{ruta}?{urllib.parse.urlencode(par)}", "1TA").decode("utf-8", "replace"))
    if str(d.get("status")) != "200":
        raise RuntimeError(f"1TA respondió {d.get('status')} en {ruta}")
    return (json.loads(d["response"]) if d.get("response") else None) or []


def listar_1ta():
    for anio in range(2017, date.today().year + 1):
        for s in _ws1("/sentencia/search", year=anio, month=0):
            rol = s["rol"].strip()
            yield dict(
                clave=f"1TA:{s['codDocumento']}", tribunal="1TA", rol=rol, documento="Sentencia",
                fecha=datetime.strptime(s["fechaSentencia"], "%d/%m/%Y").date().isoformat(),
                caratula=plano(s["caratula"]), redactor=s.get("redactor", ""),
                url=f"https://www.portaljudicial1ta.cl/sgc-web/ver-causa.html?rol={rol}&doc={s['codDocumento']}")


def pdf_1ta(d: dict) -> str:
    """El listado no trae el PDF: se llega por causa -> cuadernos -> asiento, igual que la página pública."""
    cod = d["clave"].split(":")[1]
    causa = _ws1("/ver-causa/carga-datos-causa", rolCausa=d["rol"])
    for cuad in _ws1("/ver-causa/lista-cuadernos-causa", idCausa=causa["idCausa"]):
        for a in _ws1("/ver-causa/lista-asiento-cuaderno", idCuaderno=cuad["clave"], tipoDocumento="all",
                      idUsuario="", rolUsuario=""):
            if a["codDocumento"] != cod:
                continue
            for doc in _ws1("/ver-causa/lista-documento-asiento", token="", asiento=a["codAsiento"]):
                if doc["codDocumento"] == cod and doc.get("publicado"):
                    ruta = doc.get("linkFirmando") or doc.get("linkFoleado") or doc["linkOriginal"]
                    return f"{WS1}/servlet/viewer-file?file={ruta}"
    raise RuntimeError("la causa no muestra públicamente el documento de la sentencia")


# --------------------------------------------------------------------------- 2TA
# causas.tribunalambiental.cl rechaza las descargas automáticas (403 de CloudFront), así que se usan los PDF
# que el mismo tribunal publica en su sitio: la biblioteca de medios de WordPress y su página de sentencias.
WEB2 = "https://tribunalambiental.cl"
ENLACES_2TA = j.AQUI / "juris_2ta_enlaces.txt"


def enlaces_2ta():
    yield from (x.strip() for x in ENLACES_2TA.read_text(encoding="utf-8").splitlines() if x.startswith("http"))
    vivos = 0
    try:
        pagina = bajar(f"{WEB2}/sentencias-e-informes/sentencias/", "2TA").decode("utf-8", "replace")
        for u in re.findall(r'href="([^"]+\.pdf)"', pagina, re.I):
            vivos += 1
            yield html.unescape(u)
    except (urllib.error.URLError, OSError) as e:
        print(f"2TA: su página de sentencias no responde ({e})", file=sys.stderr)
    try:
        for n in range(1, 60):
            lote = json.loads(bajar(f"{WEB2}/wp-json/wp/v2/media?search=sentencia&mime_type=application/pdf"
                                    f"&per_page=100&page={n}&_fields=source_url", "2TA"))
            vivos += len(lote)
            yield from (m["source_url"] for m in lote)
            if len(lote) < 100:
                break
    except (urllib.error.URLError, OSError, ValueError) as e:
        print(f"2TA: su biblioteca de documentos no responde ({e})", file=sys.stderr)
    if not vivos:
        print("2TA: LISTADO INCOMPLETO, solo se usan los enlaces de juris_2ta_enlaces.txt", file=sys.stderr)


def listar_2ta():
    vistos = set()
    for u in enlaces_2ta():
        u = re.sub(r"^https?://(www\.)?", "https://", urllib.parse.urljoin(WEB2, u))
        archivo = urllib.parse.unquote(u.rsplit("/", 1)[-1])
        rol = j.norm_rol(re.sub(r"_(\d+)-(\d{4})", r"-\2", archivo) if re.search(r"\d_\d+-\d{4}", archivo) else archivo)
        if "tribunalambiental.cl/wp-content/" not in u or u in vistos or not j.ES_ROL.match(rol) \
                or re.search(r"boletin|estado.diario|escrito|cuenta|informe|ficha", j.norm(archivo)):
            continue
        vistos.add(u)
        f = re.search(r"(?<![-\d])(20\d\d)[.-](0\d|1[0-2])[.-](\d\d)(?!\d)", archivo)
        g = re.search(r"(?<!\d)(\d\d)-(0\d|1[0-2])-(20\d\d)", archivo)
        clase = "Corte Suprema (casación)" if archivo.startswith("CS_") else clase_documento(archivo, u, "Sentencia")
        yield dict(clave=f"2TA:{rol}:{u.split('/uploads/')[-1]}", tribunal="2TA", rol=rol, documento=clase,
                   fecha="-".join(f.groups()) if f else f"{g[3]}-{g[2]}-{g[1]}" if g else "",
                   url=u, url_pdf=u)


def corregir_superior(d: dict, texto: str) -> None:
    """El sitio pone los fallos de tribunales superiores en la fila de la sentencia recurrida: esa fecha y ese
    redactor no son los suyos. La fecha se lee del fallo y, si no es posterior a la recurrida, queda vacía."""
    recurrida, d["redactor"] = d.get("fecha") or "", ""
    d["fecha"] = next((f for f in (j.fecha_sentencia(texto), j.fecha_sentencia(texto[-5000:]))
                       if f and f >= recurrida), "")


def completar_2ta(d: dict, texto: str) -> None:
    """El sitio no entrega carátula ni redactor: lo que se puede, sale del texto."""
    if d["documento"] == "Sentencia" and texto and not re.search(r"(?m)^.*SEGUNDO TRIBUNAL AMBIENTAL", texto[:4000]):
        d["documento"] = "Corte Suprema (casación)"
        d["fecha"] = ""
    m = re.search(r"Redact(?:ó|ada)[^.]{0,60}?[Mm]inistr[oa],?\s+(?:(?:señora?|Sra?\.|don|doña)\s+)?((?:[A-ZÁÉÍÓÚÑ][a-záéíóúñü]+\s*){2,4})",
                  texto)
    if m:
        d["redactor"] = re.sub(r"\s+", " ", m[1]).strip()


# --------------------------------------------------------------------------- 3TA
PAGINAS_3TA = {
    "https://3ta.cl/fallos/": "Sentencia",
    "https://3ta.cl/demandas-de-reparacion-por-dano-ambiental/": "Sentencia",
    "https://3ta.cl/solicitudes-de-autorizacion-de-medidas-provisionales-de-la-superintendencia-del-medio-ambiente/":
        "Resolución de medidas provisionales",
    "https://3ta.cl/consultas/": "Sentencia",
    "https://3ta.cl/inadmisibilidades/": "Inadmisibilidad",
    "https://3ta.cl/conciliaciones/": "Conciliación",
}


def fecha_texto(s: str) -> str:
    m = re.search(r"(\d{1,2})\D{0,6}?(%s)\D*(\d{4})" % "|".join(j.MESES), j.norm(s))
    return f"{m[3]}-{j.MESES[m[2]]:02d}-{int(m[1]):02d}" if m else ""


def clase_documento(etiqueta: str, url: str, defecto: str) -> str:
    e, u = j.norm(etiqueta), j.norm(urllib.parse.unquote(url).rsplit("/", 1)[-1])
    if "sintesis" in e:
        return "Síntesis"
    if re.search(r"remplazo|reemplazo", e + " " + u):
        return "Corte Suprema (reemplazo)"
    if re.search(r"casaci|suprema", e) or re.search(r"casaci|suprema|comunica-fallo", u):
        return "Corte Suprema (casación)"
    if re.search(r"\bcaa\b", re.sub(r"[-_.]", " ", u)):
        return "Corte de Apelaciones"
    return defecto


MATERIAS = {  # competencias del art. 17 de la Ley 20.600
    "2": "daño ambiental", "3": "reclamación contra resoluciones de la SMA",
    "5": "reclamación del titular contra lo resuelto en el SEIA", "6": "observaciones ciudadanas en el SEIA",
    "8": "invalidación de actos administrativos ambientales",
}


def materia_3ta(s: str) -> str:
    m = re.fullmatch(r"17 ?N[°º] ?(\d+)[.;]?(?: Ley 20\.600)?", s)
    if not m:
        return s
    return f"Art. 17 N°{m[1]} Ley 20.600" + (f": {MATERIAS[m[1]]}" if m[1] in MATERIAS else "")


def nombre(s: str) -> str:
    return re.sub(r"^(.+?) \1$", r"\1", s)  # el sitio repite algunos nombres


def filas_3ta(pagina: str, url: str, defecto: str):
    pagina = re.sub(r"(?s)<!--.*?-->", "", pagina)
    for tr in re.findall(r"(?s)<tr[^>]*>(.*?)</tr>", pagina):
        celdas = re.findall(r"(?s)<td[^>]*>(.*?)</td>", tr)
        rol = next((r for r in (j.norm_rol(plano(c).split(" Exp")[0]) for c in celdas[:4]) if j.ES_ROL.match(r)), "")
        if not rol:
            continue
        fecha = next((f for f in map(fecha_texto, map(plano, reversed(celdas))) if f), "")
        i_f = next((i for i in range(len(celdas) - 1, -1, -1) if fecha and fecha_texto(plano(celdas[i])) == fecha), 99)
        i_rol = next(i for i, c in enumerate(celdas) if j.norm_rol(plano(c).split(" Exp")[0]) == rol)
        cuerpo = celdas[i_rol + 1] if i_rol + 1 < len(celdas) else ""
        negrita = re.search(r"(?s)<b>(.*?)</b>|<strong>(.*?)</strong>", cuerpo)
        caratula = plano(negrita[1] or negrita[2]) if negrita else plano(re.split(r"<br|<a ", cuerpo)[0])
        resto = [plano(c) for c in celdas[i_f + 1:]]
        exp = re.search(r'href="(https://causas\.3ta\.cl/causes/\d+)', tr)
        vistos = set()
        for href, et in re.findall(r'(?s)<a [^>]*?href="([^"]+)"[^>]*>(.*?)</a>', tr):
            pdf = html.unescape(href).replace("//www.3ta.cl", "//3ta.cl")
            if "3ta.cl/wp-content/" not in pdf or not re.search(r"\.(pdf|docx?)$", pdf, re.I) or pdf in vistos:
                continue
            vistos.add(pdf)
            yield dict(
                clave=f"3TA:{rol}:{pdf.split('/uploads/')[-1]}", tribunal="3TA", rol=rol,
                documento=clase_documento(plano(et), pdf, defecto), fecha=fecha, caratula=caratula.strip('"'),
                redactor=nombre(resto[0]) if resto else "",
                materia=materia_3ta(resto[1]) if len(resto) > 1 else "",
                url=exp[1] if exp else url, url_pdf=pdf)


def listar_3ta():
    for url, defecto in PAGINAS_3TA.items():
        yield from filas_3ta(bajar(url, "3TA").decode("utf-8", "replace"), url, defecto)


# --------------------------------------------------------------------------- indexar
FUENTES = {"1TA": listar_1ta, "2TA": listar_2ta, "3TA": listar_3ta}


def procesar(d: dict) -> tuple[dict, str]:
    if d["tribunal"] == "1TA":
        d["url_pdf"] = pdf_1ta(d)
    datos = bajar(d["url_pdf"], d["tribunal"])
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(datos)
        f.flush()
        return d, j.texto_archivo(f.name, datos[:8])


def indexar(con, tribunales, limite=0, rehacer=False) -> int:
    fallas = 0
    for t in tribunales:
        try:
            lista = {d["clave"]: d for d in FUENTES[t]()}
        except (urllib.error.URLError, OSError, RuntimeError, ValueError) as e:
            print(f"{t}: no se pudo obtener el listado ({e})", file=sys.stderr)
            fallas += 1
            continue
        if not lista:
            print(f"{t}: el listado llegó vacío; puede haber cambiado el sitio", file=sys.stderr)
            fallas += 1
            continue
        hechas = set() if rehacer else {r[0] for r in con.execute(
            "SELECT clave FROM sentencias WHERE tribunal=? AND procesada=1", (t,))}
        pend = [d for k, d in lista.items() if k not in hechas]
        pend = pend[:limite] if limite else pend
        print(f"{t}: {len(lista)} documentos publicados, {len(pend)} por descargar", flush=True)
        with ThreadPoolExecutor(3) as ex:
            fut = {ex.submit(procesar, dict(d)): d for d in pend}
            for n, f in enumerate(as_completed(fut), 1):
                try:
                    d, texto = f.result()
                    if t == "2TA":
                        completar_2ta(d, texto)
                    if d["documento"].startswith("Corte"):
                        corregir_superior(d, texto)
                    d["fecha"] = d["fecha"] or (j.fecha_sentencia(texto) if not d["documento"].startswith("Corte") else "")
                    j.guardar(con, texto=texto, procesada=1, **d)
                except Exception as e:  # un documento malo no detiene el resto; se reintenta la próxima vez
                    fallas += 1
                    print(f"  {t} {fut[f]['rol']} ({fut[f]['documento']}): {e}", file=sys.stderr, flush=True)
                    j.guardar(con, texto="", procesada=0, **fut[f])
                if n % 25 == 0:
                    print(f"  {t}: {n}/{len(pend)}", flush=True)
    return fallas
