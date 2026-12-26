#!/usr/bin/env python3
"""Vigía de causas del Tribunal Ambiental: avisa por WhatsApp cuando cambia un expediente.

  configurar  pide teléfono y clave de CallMeBot (quedan solo en este computador)
  agregar     suma otro número de WhatsApp (con su propia clave)
  numeros     muestra los números configurados
  quitar      quita un número agregado
  probar      abre las causas, guarda un diagnóstico y dice si el portal responde
  mensaje     envía un WhatsApp de prueba
  revisar     una revisión (lo que ejecuta la tarea programada)
  instalar    programa la revisión cada 10 minutos
  desinstalar quita la programación
"""
import argparse, collections, datetime, getpass, json, os, re, ssl, subprocess, sys
import urllib.parse, urllib.request
from pathlib import Path

CAUSAS = ["https://causas.tribunalambiental.cl/causas/%s/ver" % n for n in (401278, 401146, 401120)]
BASE = Path(os.environ.get("VIGIA_DIR") or Path.home() / "vigia-causas")
CONFIG, ESTADO, LOG = BASE / "config.json", BASE / "estado.json", BASE / "vigia.log"
PENDIENTES = BASE / "pendientes.json"
MINUTOS = 10
FALLAS_PARA_AVISAR = 3
TAREA = "VigiaCausas"
# Datos que cambian solos en cada visita y no son movimientos.
VOLATIL = re.compile(r"token|expir|signature|timestamp|csrf|nonce|visit|server_?time|request_?id", re.I)
RELATIVO = re.compile(r"^hace\s+(un|una|unos|unas|\d+)\b", re.I)


class Falla(Exception):
    pass


def log(txt):
    BASE.mkdir(parents=True, exist_ok=True)
    if LOG.exists() and LOG.stat().st_size > 1_000_000:
        LOG.replace(LOG.with_suffix(".anterior.log"))
    with LOG.open("a", encoding="utf-8") as f:
        f.write("%s %s\n" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), txt))
    if sys.stdout:
        print(txt)


def leer(ruta, defecto):
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return defecto


def guardar(ruta, datos):
    BASE.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.touch(mode=0o600)
    tmp.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    tmp.replace(ruta)


# --- lectura del portal ---

def abrir_navegador(p):
    propio = os.environ.get("VIGIA_NAVEGADOR")
    if propio:
        return p.chromium.launch(executable_path=propio)
    for canal in ("chrome", "msedge", None):
        try:
            return p.chromium.launch(channel=canal) if canal else p.chromium.launch()
        except Exception:
            continue
    raise Falla("no encontré Chrome ni Edge en este computador")


def aplanar(dato, clave=""):
    if isinstance(dato, dict):
        for k, v in dato.items():
            if not VOLATIL.search(str(k)):
                yield from aplanar(v, str(k))
    elif isinstance(dato, list):
        for v in dato:
            yield from aplanar(v, clave)
    elif dato not in (None, ""):
        valor = str(dato)
        if valor.startswith("http"):
            valor = valor.split("?")[0]  # los enlaces firmados cambian en cada visita
        yield "%s: %s" % (clave, valor)


def cargar(navegador, url, diagnostico=None):
    """Devuelve {'texto': [...], 'datos': [...]} o lanza Falla si la lectura no es confiable."""
    anfitrion = urllib.parse.urlsplit(url).hostname
    propio = lambda u: (urllib.parse.urlsplit(u).hostname or "").endswith(
        ("tribunalambiental.cl", anfitrion))
    ctx = navegador.new_context(locale="es-CL", timezone_id="America/Santiago",
                                viewport={"width": 1400, "height": 1000})
    pagina = ctx.new_page()
    respuestas, problemas = [], []

    def al_responder(r):
        if r.request.resource_type in ("xhr", "fetch") and propio(r.url):
            respuestas.append(r)

    def al_fallar(r):
        if r.resource_type in ("xhr", "fetch", "script") and propio(r.url) and "ABORTED" not in (r.failure or ""):
            problemas.append("sin conexión con %s" % urllib.parse.urlsplit(r.url).hostname)

    pagina.on("response", al_responder)
    pagina.on("requestfailed", al_fallar)
    try:
        try:
            r = pagina.goto(url, timeout=60000, wait_until="domcontentloaded")
            try:
                pagina.wait_for_load_state("networkidle", timeout=30000)
            except Exception:
                pass
            pagina.wait_for_timeout(2500)
            texto = pagina.inner_text("body")
        except Exception as e:
            raise Falla("no se pudo abrir la página (%s)" % str(e).splitlines()[0][:120])
        datos, detalle = [], []
        for x in respuestas:
            if x.status in (403, 429) or x.status >= 500:
                problemas.append("el servidor de datos respondió %d" % x.status)
            cuerpo = None
            if x.ok:
                try:
                    cuerpo = x.json()
                    if "nombre_titular" not in json.dumps(cuerpo):  # ministro de turno: no es de la causa
                        datos += list(aplanar(cuerpo))
                except Exception:
                    pass
            detalle.append({"url": x.url.split("?")[0], "estado": x.status, "contenido": cuerpo})
        if diagnostico:
            diagnostico.mkdir(parents=True, exist_ok=True)
            n = re.sub(r"\D+", "", urllib.parse.urlsplit(url).path) or "causa"
            pagina.screenshot(path=str(diagnostico / (n + ".png")), full_page=True)
            (diagnostico / (n + ".txt")).write_text(texto, encoding="utf-8")
            (diagnostico / (n + ".json")).write_text(
                json.dumps(detalle, ensure_ascii=False, indent=1), encoding="utf-8")
        if r is None or r.status >= 400:
            raise Falla("el portal respondió %s" % (r.status if r else "nada"))
        if problemas:
            raise Falla(problemas[0])
        lineas = [re.sub(r"\s+", " ", l).strip() for l in texto.splitlines()]
        lineas = [l for l in lineas if l and not RELATIVO.match(l) and not l.startswith("Ministro/a de turno")]
        if len(lineas) < 5:
            raise Falla("la página llegó casi vacía")
        return {"texto": lineas, "datos": datos}
    finally:
        ctx.close()


def nuevos(antes, ahora, confirmacion):
    """Elementos nuevos presentes en dos lecturas seguidas (descarta ruido)."""
    a = collections.Counter(antes)
    return list(((collections.Counter(ahora) - a) & (collections.Counter(confirmacion) - a)).elements())


def comparar(navegador, url, previo):
    """Devuelve (lectura a guardar, novedades)."""
    ahora = cargar(navegador, url)
    if previo is None:
        return ahora, []
    for parte in ("texto", "datos"):
        if len(ahora[parte]) < len(previo[parte]) / 2:
            raise Falla("la página llegó incompleta")
    if not any(collections.Counter(ahora[p]) - collections.Counter(previo[p]) for p in ("texto", "datos")):
        return ahora, []
    otra = cargar(navegador, url)
    for parte in ("texto", "datos"):
        if len(otra[parte]) < len(previo[parte]) / 2:
            raise Falla("la página llegó incompleta")
    nov, lectura = {}, {}
    for parte in ("texto", "datos"):
        nov[parte] = nuevos(previo[parte], ahora[parte], otra[parte])
        # Lo que solo salió en una de las dos lecturas no se da por visto: se evalúa en la próxima revisión.
        sin_confirmar = (collections.Counter(otra[parte]) - collections.Counter(previo[parte])
                         - collections.Counter(nov[parte]))
        lectura[parte] = []
        for l in otra[parte]:  # conserva el orden de la página, que separa un trámite de otro
            if sin_confirmar[l] > 0:
                sin_confirmar[l] -= 1
            else:
                lectura[parte].append(l)
    # Lo visible es más legible; los datos internos cubren lo que quede en otra hoja de la tabla.
    return lectura, resumir(previo["texto"], lectura["texto"], nov["texto"]) or nov["datos"]


FECHA = re.compile(r"^\d{2}/\d{2}/\d{4}$")
RELLENO = re.compile(r"^(Por resolver|Documentos|Reservado|C[UT]|\+?\d+|[A-ZÑ]{2}|.+ \(\d+\)|Página \d+ de \d+)$")


def tramites(lineas):
    """Bloques de la página: cada trámite es un título seguido de su fecha."""
    inicios = []
    for i, l in enumerate(lineas):
        if FECHA.match(l) and i:
            inicios.append(i - 2 if lineas[i - 1] == "Reservado" and i > 1 else i - 1)
    for n, i in enumerate(inicios):
        bloque = lineas[i:inicios[n + 1] if n + 1 < len(inicios) else i + 12]
        fecha = next((l for l in bloque if FECHA.match(l)), "")
        fojas = next((l for l in bloque if l.startswith("Fojas:") and "—" not in l), "")
        autor = next((l.split(": ", 1)[1] for l in bloque if l.startswith("Ingresado por: ")), "")
        yield (bloque[0], fecha, fojas), autor, bloque


def resumir(antes, ahora, nov):
    """Convierte las líneas nuevas en un trámite por línea, para que ninguno quede oculto en el aviso."""
    vistos = collections.Counter(t[0] for t in tramites(antes))
    salida, resto = [], collections.Counter(nov)
    for clave, autor, bloque in tramites(ahora):
        if vistos[clave] > 0:
            vistos[clave] -= 1
        elif resto[clave[0]] > 0 or resto[clave[1]] > 0:
            titulo = clave[0] if len(clave[0]) <= 160 else clave[0][:160] + "…"
            salida.append(" | ".join(x for x in (titulo, clave[1], clave[2], autor) if x))
            resto -= collections.Counter(bloque)
    otros = list(resto.elements())
    utiles = [l for l in otros if not RELLENO.match(l)]
    return salida + (utiles if salida or utiles else otros)


# --- WhatsApp (CallMeBot) ---

def destinos(cfg):
    if not cfg.get("telefono"):
        raise Falla("falta configurar WhatsApp (python vigia.py configurar)")
    return [{"telefono": cfg["telefono"], "clave": cfg["clave"]}] + cfg.get("otros", [])


def oculto(tel):
    return "…" + tel[-4:]


def enviar(cfg, texto):
    """Envía a todos. Si solo algunos fallan, su mensaje queda pendiente para la próxima revisión."""
    fallidos, error, todos = [], None, destinos(cfg)
    for d in todos:
        try:
            enviar_a(d, texto)
        except Falla as e:
            error = e
            fallidos.append({"telefono": d["telefono"], "texto": texto})
            log("FALLA envío a %s: %s" % (oculto(d["telefono"]), e))
    if len(fallidos) == len(todos):
        raise error
    if fallidos:
        guardar(PENDIENTES, (leer(PENDIENTES, []) + fallidos)[-20:])


def enviar_pendientes(cfg):
    pendientes = leer(PENDIENTES, [])
    if not pendientes:
        return
    por_numero, quedan = {d["telefono"]: d for d in destinos(cfg)}, []
    for m in pendientes:
        if m["telefono"] not in por_numero:
            continue  # número quitado
        try:
            enviar_a(por_numero[m["telefono"]], m["texto"])
            log("aviso pendiente enviado a %s" % oculto(m["telefono"]))
        except Falla as e:
            quedan.append(m)
            log("FALLA envío pendiente a %s: %s" % (oculto(m["telefono"]), e))
    guardar(PENDIENTES, quedan)


def enviar_a(destino, texto):
    q = urllib.parse.urlencode({"phone": destino["telefono"], "text": texto, "apikey": destino["clave"]})
    try:
        import certifi
        tls = ssl.create_default_context(cafile=certifi.where())
        base = os.environ.get("VIGIA_WHATSAPP", "https://api.callmebot.com/whatsapp.php")
        with urllib.request.urlopen(base + "?" + q, timeout=60,
                                    context=tls if base.startswith("https") else None) as r:
            estado, cuerpo = r.status, r.read(5000).decode("utf-8", "replace")
    except Exception as e:  # sin imprimir la dirección: lleva la clave
        raise Falla("no se pudo enviar el WhatsApp (%s %s)" % (type(e).__name__, getattr(e, "code", "")))
    if estado != 200 or re.search(r"invalid|error|not allowed", cuerpo, re.I):
        raise Falla("CallMeBot rechazó el mensaje (respuesta %s); revisa teléfono y clave" % estado)
    # CallMeBot solo confirma que recibió el pedido, no que WhatsApp lo entregó: se anota lo que dijo.
    dicho = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", cuerpo))
    for secreto in (destino["clave"], destino["telefono"].lstrip("+")):
        dicho = dicho.replace(secreto, "***")
    log("CallMeBot aceptó el mensaje para %s: %s" % (oculto(destino["telefono"]), dicho.strip()[:300]))


def mensaje_novedad(url, nov, texto=()):
    rol = next((l.replace("Causa Rol ", "") for l in texto if l.startswith("Causa Rol ")), nombre(url))
    lineas = ["• " + n[:300] for n in nov[:15]]
    if len(nov) > 15:
        lineas.append("ATENCIÓN: hay %d cambios más que no caben aquí; revisa la causa." % (len(nov) - 15))
    return "Movimiento en causa %s\n%s\n%s" % (rol, "\n".join(lineas), url)


def nombre(url):
    m = re.search(r"/causas/(\d+)", url)
    return m.group(1) if m else url


# --- comandos ---

def con_navegador(f):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        nav = abrir_navegador(p)
        try:
            return f(nav)
        finally:
            nav.close()


def revisar():
    cfg, estado = leer(CONFIG, {}), leer(ESTADO, {})
    fallas = []
    try:
        enviar_pendientes(cfg)
    except Falla as e:
        log("FALLA %s" % e)

    def todo(nav):
        for url in cfg.get("causas", CAUSAS):
            try:
                previo = estado.get(url)
                lectura, nov = comparar(nav, url, previo)
                if nov:
                    log("%s novedades: %s" % (nombre(url), " // ".join(nov)[:1500]))
                    enviar(cfg, mensaje_novedad(url, nov, lectura["texto"]))  # si falla, no se guarda y se reintenta
                estado[url] = lectura
                guardar(ESTADO, estado)
                log("%s: %s" % (nombre(url), "primera lectura guardada" if previo is None
                                else "%d novedades, aviso aceptado por CallMeBot" % len(nov) if nov else "sin cambios"))
            except Falla as e:
                fallas.append("%s: %s" % (nombre(url), e))
                log("FALLA " + fallas[-1])

    try:
        con_navegador(todo)
    except Exception as e:
        fallas.append("navegador: %s" % str(e).splitlines()[0][:150])
        log("FALLA " + fallas[-1])

    salud = estado.setdefault("_salud", {"seguidas": 0, "avisada": False, "diario": ""})
    salud["seguidas"] = salud["seguidas"] + 1 if fallas else 0
    try:
        if salud["seguidas"] >= FALLAS_PARA_AVISAR and not salud["avisada"]:
            enviar(cfg, "El vigía NO está pudiendo revisar las causas:\n%s\n"
                        "Revísalas a mano hasta nuevo aviso." % "\n".join(fallas))
            salud["avisada"] = True
        elif not fallas and salud["avisada"]:
            enviar(cfg, "El vigía volvió a revisar las causas con normalidad.")
            salud["avisada"] = False
        ahora = datetime.datetime.now()
        hoy = ahora.date().isoformat()
        if cfg.get("diario") and not fallas and ahora.hour >= 9 and salud["diario"] != hoy:
            enviar(cfg, "Vigía activo: las %d causas se están revisando." % len(cfg.get("causas", CAUSAS)))
            salud["diario"] = hoy
    except Falla as e:
        log("FALLA %s" % e)
    guardar(ESTADO, estado)
    return 1 if fallas else 0


def probar():
    carpeta, malas = BASE / "diagnostico", []

    def todo(nav):
        for url in leer(CONFIG, {}).get("causas", CAUSAS):
            try:
                r = cargar(nav, url, carpeta)
                print("OK     %s: %d líneas y %d datos leídos" % (nombre(url), len(r["texto"]), len(r["datos"])))
            except Falla as e:
                malas.append(url)
                print("FALLA  %s: %s" % (nombre(url), e))

    con_navegador(todo)
    print("Diagnóstico guardado en %s" % carpeta)
    return 1 if malas else 0


def pedir_numero(pregunta):
    tel = re.sub(r"[^\d]", "", input(pregunta))
    if len(tel) < 10:
        raise Falla("ese número parece incompleto; debe incluir el código de país")
    return "+" + tel


def pedir_clave():
    return getpass.getpass("Clave (apikey) de CallMeBot de ese número, no se verá al escribir: ").strip()


def agregar():
    cfg = leer(CONFIG, {})
    actuales = destinos(cfg)
    tel = pedir_numero("Número a agregar, con código de país (ej. 56912345678): ")
    if tel == cfg["telefono"]:
        raise Falla("ese ya es el número principal")
    nuevo = {"telefono": tel, "clave": pedir_clave()}
    enviar_a(nuevo, "Prueba del vigía de causas: este número recibirá los avisos de movimientos.")
    cfg["otros"] = [d for d in actuales[1:] if d["telefono"] != tel] + [nuevo]
    guardar(CONFIG, cfg)
    print("Número agregado. Confirma que le llegó el mensaje de prueba.")
    return numeros()


def numeros():
    for i, d in enumerate(destinos(leer(CONFIG, {}))):
        print("%s%s" % (d["telefono"], " (principal)" if i == 0 else ""))
    return 0


def quitar():
    cfg = leer(CONFIG, {})
    numeros()
    tel = pedir_numero("Número agregado que quieres quitar: ")
    quedan = [d for d in cfg.get("otros", []) if d["telefono"] != tel]
    if len(quedan) == len(cfg.get("otros", [])):
        raise Falla("ese número no está entre los agregados")
    cfg["otros"] = quedan
    guardar(CONFIG, cfg)
    print("Número quitado.")
    return numeros()


def configurar():
    cfg = leer(CONFIG, {})
    tel = pedir_numero("Tu WhatsApp con código de país (ej. 56912345678): ")
    clave = pedir_clave()
    diario = input("¿Mensaje diario a las 9 confirmando que sigue activo? (s/n): ").strip().lower().startswith("s")
    cfg.update(telefono=tel, clave=clave, diario=diario)
    guardar(CONFIG, cfg)
    return mensaje()


def mensaje():
    enviar(leer(CONFIG, {}), "Prueba del vigía de causas: si lees esto, WhatsApp quedó listo.")
    print("Confirma en tu teléfono que llegó: CallMeBot puede aceptar un mensaje y no entregarlo.")
    return 0


def instalar():
    if sys.platform != "win32":
        print("La programación automática está hecha solo para Windows.")
        return 1
    py = Path(sys.executable).with_name("pythonw.exe")  # sin ventana
    subprocess.run(["schtasks", "/Create", "/F", "/TN", TAREA, "/SC", "MINUTE", "/MO", str(MINUTOS),
                    "/TR", '"%s" "%s" revisar' % (py, Path(__file__).resolve())], check=True)
    # Por defecto Windows no ejecuta tareas con el notebook a batería.
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "$ErrorActionPreference='Stop'; Set-ScheduledTask -TaskName %s -Settings "
                        "(New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
                        "-StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 9)) | Out-Null" % TAREA])
    if r.returncode:
        print("Aviso: con el notebook a batería la revisión podría no ejecutarse.")
    print("Listo: revisión cada %d minutos con el computador encendido y tu sesión de Windows iniciada." % MINUTOS)
    return 0


def desinstalar():
    subprocess.run(["schtasks", "/Delete", "/F", "/TN", TAREA], check=True)
    print("Programación quitada.")
    return 0


if __name__ == "__main__":
    ordenes = {f.__name__: f for f in (configurar, agregar, numeros, quitar, probar, mensaje, revisar, instalar, desinstalar)}
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("orden", choices=ordenes)
    try:
        sys.exit(ordenes[ap.parse_args().orden]())
    except Falla as e:
        log("FALLA %s" % e)
        sys.exit(1)
