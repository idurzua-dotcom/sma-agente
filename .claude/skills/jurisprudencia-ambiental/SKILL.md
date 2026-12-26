---
name: jurisprudencia-ambiental
description: Busca sentencias de los Tribunales Ambientales de Chile (1TA Antofagasta, 2TA Santiago, 3TA Valdivia) y los fallos de la Corte Suprema asociados, en su texto completo, por palabras clave o describiendo un caso. Úsala cuando el usuario pida jurisprudencia, sentencias, fallos, criterios o precedentes ambientales, o quiera fundamentar un caso, una reclamación o una demanda por daño ambiental.
---

# Jurisprudencia de los Tribunales Ambientales

La herramienta es `jurisprudencia.py` (raíz del proyecto). La base `jurisprudencia.db` se crea sola desde `datos/`.

## Pasos

1. `python3 jurisprudencia.py estado` muestra cuántas sentencias hay por tribunal y hasta qué fecha.
   Si hacen falta fallos recientes: `python3 jurisprudencia.py indexar` (solo baja lo nuevo).
2. Traduce el caso a **varias** búsquedas: el concepto jurídico, sus sinónimos y los hechos. Parte amplio y afina.
   `caso "descripción libre"` ordena por coincidencia de palabras y sirve para explorar.
3. **Lee los pasajes antes de citar**: `ver ROL --tribunal 3TA --texto "palabras"` o `--pagina N`.
   Distingue lo que *resuelve el tribunal* de lo que *alegan las partes*: un extracto puede ser una alegación desechada.
4. Revisa si hay fallo superior: `buscar --rol ROL --tribunal 3TA`. Si la Corte Suprema casó la sentencia, dilo.
   Que no aparezca no prueba que no exista: solo están los que publican los tribunales.
5. Responde con tribunal, rol, fecha, carátula, página/foja, cita textual breve y link al PDF; explica por qué sirve al
   caso, e incluye también las sentencias **adversas**. Nunca cites un rol o un pasaje que no hayas visto en la salida.

## Sintaxis de `buscar`

| Necesidad | Escribir |
|---|---|
| Todas las palabras | `'humedal elusión'` |
| Cualquiera | `'acuífero|napa'` |
| Frase exacta | `'"legitimación activa"'` |
| Excluir | `'"daño ambiental" -prescripción'` |
| Palabras cercanas (a 10 o menos) | `'"daño significativo"~10'` |

No importan tildes ni mayúsculas. Una palabra suelta de 4 letras o más incluye sus terminaciones (`humedal` halla
`humedales`); entre comillas es exacta.

Filtros: `--tribunal 1TA,3TA`, `--tipo R|D|S|C`, `--documento sentencia|casación|reemplazo|síntesis|inadmisibilidad|conciliación`,
`--rol`, `--caratula`, `--redactor`, `--desde`, `--hasta`, `--orden relevancia|fecha|antigua`, `--limite`, `--extractos`,
`--formato texto|csv|json`.

## Cobertura

- **1TA y 3TA**: todo lo que publican. **2TA**: `causas.tribunalambiental.cl` rechaza descargas automáticas, así que se usan los
  PDF de `tribunalambiental.cl`. Si `indexar` avisa `LISTADO INCOMPLETO`, solo están los enlaces de `juris_2ta_enlaces.txt`:
  **adviértelo al usuario**. Se completa agregando enlaces ahí o con `importar CARPETA --tribunal 2TA` (PDF bajados a mano).
- Las sentencias escaneadas se leen con OCR (`tesseract` con idioma `spa`; en Ubuntu,
  `apt-get install -y tesseract-ocr tesseract-ocr-spa poppler-utils`). Instálalo **antes** de `indexar`.

## Actualizar el buscador web

Página `web/jurisprudencia.html`, datos en `web/juris/`. Publicado en: https://claude.ai/artifact/Paqp3xPF1SxcbVfzzLSBdn

1. `python3 jurisprudencia.py indexar`, en segundo plano. Las descargas fallidas se reintentan al repetirlo.
2. `python3 jurisprudencia.py exportar`. Si hay menos documentos que antes, algo falló: no publiques.
3. Republica en el mismo link: `web/jurisprudencia.html` como `index.html` y cada `web/juris/*.json` como `juris/*.json`.
