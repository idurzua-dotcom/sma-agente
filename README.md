# Agente de búsqueda SNIFA por hecho infraccional

[SNIFA](https://snifa.sma.gob.cl/Sancionatorio) (Superintendencia del Medio Ambiente) solo deja filtrar
procedimientos sancionatorios por nombre, categoría, región, comuna y rol. Este agente descarga la ficha de
cada expediente (pestañas **Hechos considerados** y **Sanciones**) a una base SQLite local, para filtrar por:

- texto del **hecho infraccional** (sin distinguir mayúsculas ni tildes; Y / O / frase / exclusión)
- **instrumento infringido** (RCA, NE:38/2011, elusión, PPDA…)
- letra del **Art. 35 LOSMA** y **clasificación del Art. 36** (leve / grave / gravísima)
- **sanción** y **multa por hecho (UTA)**
- categoría, región, estado, titular, rol y fecha de inicio

## Cómo usarlo sin instalar nada

1. **Desde Claude, en lenguaje natural:** abre una sesión en [claude.ai/code](https://claude.ai/code) con este repositorio
   seleccionado y pregunta, por ejemplo: *"dime todos los hechos que incluyan 'filtro de manga'"*. Claude usa la skill
   `snifa-hechos` y ejecuta el programa en la nube, así que no necesitas Python. El entorno debe permitir el dominio
   `snifa.sma.gob.cl`. En una sesión nueva, la primera consulta reconstruye el índice (unos 20–40 min), o se puede usar
   el modo `en-vivo`, que solo baja un subconjunto.
2. **Buscador web:** `web/index.html` con `web/snifa-datos.json` es una página que filtra los hechos en el navegador.
   Está publicada en https://claude.ai/artifact/L4jLjxFcvC9yR9SZJ6Kzmv y una tarea programada la actualiza cada dos días.
   Para actualizarla a mano, pide en una sesión de Claude con este repositorio: *"actualiza el buscador web"*.
   El procedimiento está en `.claude/skills/snifa-hechos/SKILL.md`.

## Uso por línea de comandos

Requisito: Python 3.9 o superior. No usa dependencias externas.

## Uso

Construir o actualizar el índice. La primera vez tarda 20–40 min; después solo baja lo nuevo o abierto.

```bash
python3 snifa.py indexar
```

Elusiones (letra b) por extracción de áridos desde 2024:

```bash
python3 snifa.py buscar --hecho "aridos" --infraccion b --desde 2024-01-01
```

Ruido nocturno en la RM con multa, exportado a CSV:

```bash
python3 snifa.py buscar --hecho '"presion sonora"|"ruido nocturno"' --region metropolitana --con-multa --formato csv > ruido_rm.csv
```

Sin índice: consulta SNIFA solo para un subconjunto.

```bash
python3 snifa.py en-vivo --categoria "pesca y acuicultura" --hecho '"produccion maxima"|sobreprodu' --clasificacion graves
```

Ver cómo están redactados los valores en SNIFA:

```bash
python3 snifa.py valores infraccion
```

Ficha completa de un expediente (JSON con documentos y links):

```bash
python3 snifa.py ficha D-244-2026
```

`python3 snifa.py buscar -h` lista todos los filtros.

## Como agente de Claude Code

Al abrir esta carpeta con Claude Code quedan disponibles:

- la skill `snifa-hechos` (`.claude/skills/snifa-hechos/SKILL.md`), que se activa al preguntar en lenguaje
  natural, por ejemplo: *"¿Qué empresas salmoneras fueron sancionadas por sobreproducción y con cuánto?"*
- el subagente `snifa-buscador` (`.claude/agents/snifa-buscador.md`)

## Notas

- Los datos son públicos y vienen de `snifa.sma.gob.cl`. El agente limita la carga a unas 3 peticiones por segundo.
- La base se guarda en `snifa.db`, que no se sube al repositorio: si no existe, se recrea en segundos desde
  `web/snifa-datos.json` y después `indexar` solo descarga lo nuevo o abierto.
- Los datos más recientes están en el buscador publicado (no en este repositorio): la tarea automática parte de
  ahí, actualiza y republica. `web/snifa-datos.json` aquí es solo una semilla y puede estar desactualizado.
- Su ubicación se puede cambiar con `--db` o con la variable de entorno `SNIFA_DB`.

## Monitor de noticias: Anglo American

`noticias.py` busca noticias sobre Anglo American en medios chilenos (Google News, Bing News y feeds) y muestra
solo las nuevas. Cuatro tareas programadas intercaladas lo ejecutan cada 15 minutos, de 7:01 a 23:46 (hora de Chile), avisan lo nuevo
(notificación y correo) y actualizan el historial en https://claude.ai/artifact/13ibs2PCLecv5HRAYGXAVe. El procedimiento está en
`.claude/skills/noticias-anglo/SKILL.md`.

```bash
python3 noticias.py actualizar
```
