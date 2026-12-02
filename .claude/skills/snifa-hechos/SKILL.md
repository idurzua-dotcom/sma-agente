---
name: snifa-hechos
description: Busca procedimientos sancionatorios de la Superintendencia del Medio Ambiente de Chile (SMA, plataforma SNIFA) filtrando por hecho infraccional, instrumento infringido, letra del Art. 35 LOSMA, clasificación (leve/grave/gravísima), sanción, multa, categoría, región, titular o fechas. Úsala cuando el usuario pida buscar, contar, comparar o exportar expedientes o infracciones de la SMA / SNIFA.
---

# Búsqueda de hechos infraccionales en SNIFA

La herramienta es `snifa.py`, en la raíz de este proyecto (solo usa la biblioteca estándar de Python).
Guarda un índice local en `snifa.db` con cada expediente y sus hechos infraccionales.

## Pasos

1. Mira el estado del índice: `python3 snifa.py estado`.
   - Si está vacío o es muy antiguo (más de unos 7 días) y la consulta abarca todo el universo, actualízalo con `python3 snifa.py indexar`. La primera vez tarda 20–40 min; después solo baja los expedientes nuevos o abiertos. Ejecútalo en segundo plano y avisa al usuario.
   - Si la consulta trae un filtro básico (categoría, región, nombre o rol), puedes usar `en-vivo`, que consulta SNIFA solo para ese subconjunto.
2. Traduce la petición a filtros (ver abajo). Si no sabes cómo está redactado algo en SNIFA, explora primero con `python3 snifa.py valores infraccion|instrumento|clasificacion|sancion|estado|categoria|region`.
3. Ejecuta `buscar`. Si hay muchos resultados, usa `--solo-expedientes` o `--formato csv > archivo.csv` y resume.
4. Responde en español con: número de hechos y de expedientes, los casos más relevantes (rol, titular, estado, clasificación, multa) y el link a la ficha de cada uno. Di qué filtros usaste para que el usuario pueda afinarlos.

## Filtros de `buscar` / `en-vivo`

| Necesidad | Opción |
|---|---|
| Palabras en la descripción del hecho | `--hecho "ruido nocturno"` (espacio = Y) · `--hecho "ruido|sonora"` (`|` = O) · `--hecho '"sin contar con RCA"'` (frase) · `--hecho '"produccion maxima"|sobreprodu nocturno'` (frase dentro de una alternativa). Una frase de varias palabras **debe ir entre comillas dobles**; si no, cada palabra se exige por separado. |
| Excluir palabras | `--excluir "elusión"` |
| Buscar en hecho + instrumento + infracción a la vez | `--texto "..."` |
| Instrumento infringido | `--instrumento "NE:38/2011"`, `--instrumento "elusión"`, `--instrumento "RCA"` |
| Letra del Art. 35 LOSMA | `--infraccion b` o `--infraccion a,h` (también acepta texto). Infracciones de la Ley REP: `--infraccion rep:a` |
| Clasificación Art. 36 | `--clasificacion leves`, `graves`, `gravísimas` (coma para varias) |
| Con multa / multa mínima por hecho (UTA) | `--con-multa`, `--multa-min 100` |
| Expediente | `--categoria`, `--region`, `--estado "Terminado - Sanción"`, `--titular`, `--expediente D-244-2026`, `--desde 2023-01-01`, `--hasta 2024-12-31` |
| Salida | `--formato texto|csv|json`, `--limite N` (0 = todos), `--solo-expedientes` |

Las búsquedas de texto no distinguen mayúsculas ni tildes.

## Otros comandos

- `python3 snifa.py ficha D-244-2026`: ficha completa en JSON (hechos, sanciones, documentos con links de descarga, fiscalizaciones).
- `python3 snifa.py en-vivo --categoria minería --region "los lagos" --hecho áridos`: sin índice previo; requiere `--nombre`, `--categoria`, `--region` o `--expediente`.

## Ejemplos de traducción

- "Infracciones por ruido en discotecas de la RM sancionadas con multa" → `buscar --hecho '"presion sonora"|ruido' --region metropolitana --con-multa`
- "Elusiones de extracción de áridos en el sur desde 2024" → `buscar --infraccion b --hecho "aridos" --region "los lagos,los rios,araucania" --desde 2024-01-01`
- "Incumplimientos graves de RCA en salmoneras" → `buscar --categoria "pesca y acuicultura" --infraccion a --clasificacion graves`
- "Sobreproducción en centros de cultivo" → `buscar --hecho '"produccion maxima"|sobreprodu|"aumento de la produccion"' --categoria pesca`

## Notas

- Las letras del Art. 35 que trae SNIFA llevan su texto completo; muestra ese texto, no lo inventes.
- Los datos son públicos y vienen de https://snifa.sma.gob.cl. Si una petición falla por red, el entorno debe permitir el dominio `snifa.sma.gob.cl`.
- No hagas más de unas 3–4 peticiones por segundo a SNIFA (los valores por defecto `--hilos 3 --pausa 0.3` ya respetan eso).

## Actualizar el buscador web publicado

Buscador web: **https://claude.ai/artifact/L4jLjxFcvC9yR9SZJ6Kzmv** (página `web/index.html` con los datos en `web/snifa-datos.json`).
Cuando pidan actualizarlo (o en la tarea programada):

1. `python3 snifa.py indexar`. Si `snifa.db` no existe, se crea primero desde `web/snifa-datos.json` y luego solo se descargan los expedientes nuevos o abiertos (~15 min). Ejecútalo en segundo plano y espera a que termine. Revisa que el resumen final no muestre líneas `ERROR` masivas; si SNIFA no responde (red bloqueada o caída), detente y repórtalo **sin publicar**.
2. `python3 exportar_web.py` regenera `web/snifa-datos.json`. Comprueba que tenga al menos tantos expedientes como antes; si son muchos menos, algo falló: no publiques.
3. Republica en el mismo link con la herramienta Artifact: primero `action: "read"` con `url` = el link de arriba; luego `publish` con `url` = ese link, `file_path` = `web/index.html` y `files` = `{"snifa-datos.json": "web/snifa-datos.json"}`. Nunca publiques sin `url`, porque eso crea otro link.
4. Haz commit de `web/snifa-datos.json` (y de cualquier cambio de código) con un mensaje como `Actualiza datos SNIFA AAAA-MM-DD` y haz push a `main`. `snifa.db` no se sube (está en `.gitignore`).
5. Informa cuántos expedientes y hechos nuevos hubo respecto de la versión anterior.
