# archivo

Captura automática de noticias uruguayas → historias con hechos (con
procedencia) y proposiciones. Ver [docs/PLAN_2027.md](../docs/PLAN_2027.md).

## Puesta en marcha

```bash
poetry run python manage.py migrate
poetry run python manage.py cargar_medios      # medios iniciales (§16 del plan)
poetry run python manage.py detectar_feeds     # busca RSS/sitemaps (requiere red abierta)
```

Revisar en `/admin/archivo/medio/` los que quedaron sin feeds y cargarlos a mano.

Las tareas periódicas las corre `manage.py tick` (servicio cron de Railway
cada 15 min; ver `core/management/commands/tick.py`). No hace falta Celery ni
Redis: sin `REDIS_URL` el cache es una tabla en Postgres y las tasks corren en
línea.

| Tarea | Frecuencia |
|---|---|
| `medios` (carga medios y detecta feeds faltantes) | cada 23 h |
| `ciclo_ingesta` | cada 30 min |
| `procesar_historias` (incluye fusión de duplicadas) | cada 15 min |
| `recrawls`, `cerrar_historias` | cada hora |
| `fichas` (Wikidata y Wikipedia de las entidades) | cada hora, cupo diario |
| `burbujas` | diaria desde 02:15 |
| `jornada` | diaria desde 05:30 |
| `resumen_staff` | diaria desde 09:00 |

`manage.py tick --listar` muestra la última corrida; `--forzar X` corre una ya.

## Variables de entorno

| Variable | Default | Para qué |
|---|---|---|
| `INGESTA_ACTIVA` | `True` | Kill-switch de toda la ingesta |
| `EXTRACTOR` | `trafilatura` | `cloudflare` en producción |
| `CLOUDFLARE_ACCOUNT_ID` | — | Cuenta Cloudflare |
| `CLOUDFLARE_API_TOKEN` | — | Token con Browser Rendering (Edit) + Workers AI (Read) |
| `EMBEDDER` | `workers_ai` | `workers_ai` / `litellm` |
| `DECIDER` | `jev` | `jev` / `llm` |
| `TYPESAFE_API_KEY` | — | Key de Jev (o la de OpenRouter si se usa `TYPESAFE_BASE_URL`) |
| `TYPESAFE_BASE_URL` | `https://api.typesafe.ai` | `https://openrouter.ai/api` para ir por OpenRouter |
| `TYPESAFE_DEFAULT_MODEL` | `jev-latest` | `jev-latest` también funciona vía OpenRouter |
| `OPENROUTER_API_KEY` | — | LLM de historias (ya existente) |
| `ARCHIVO_LLM_MODELS` | Haiku 5.5 → GPT-6-luna → GPT-5-nano | Modelos en orden de fallback, separados por coma |
| `SNAPSHOT_STORAGE` | `local` | `r2` en producción |
| `R2_ACCESS_KEY_ID` / `R2_SECRET_ACCESS_KEY` / `R2_BUCKET` | — / — / `memoria-snapshots` | Credenciales R2 |
| `MAX_EXTRACCIONES_DIA` | `150` | Cupo diario de extracciones |
| `MAX_TONOS_DIA` | `500` | Cupo diario de llamadas para el tono hacia personas (`archivo/tonos.py`) |
| `TONOS_POR_CORRIDA` | `30` | Notas como máximo por corrida del tick (`archivo/tonos.py`) |
| `ENRIQUECEDOR` | `wikidata` | `wikidata` / `fake` (fichas de entidades, `archivo/entidades_wikidata.py`) |
| `MAX_ENRIQUECIMIENTOS_DIA` / `ENRIQUECER_POR_CORRIDA` | `100` / `15` | Cupo diario y por corrida de entidades consultadas |
| `UMBRAL_WIKIDATA` / `MARGEN_WIKIDATA` | `0.8` / `0.2` | Jev: mínimo para asociar un candidato y ventaja sobre el segundo |
| `MIN_HECHOS_ENRIQUECER` | `2` | Hechos mínimos para buscar la ficha |
| `REFRESCO_FICHA_DIAS` / `REINTENTO_FICHA_DIAS` | `30` / `14` | Cuándo refrescar una ficha y cuándo reintentar las no asociadas |
| `TONOS_SEGUNDOS_POR_CORRIDA` | `600` | Tiempo máximo por corrida del tick |
| `UMBRAL_TONO` | `0.5` | Mínimo de Jev para aceptar un tono |
| `TONOS_LLM_MODELS` | (los de `ARCHIVO_LLM_MODELS`) | Modelos para el tono |
| `RECRAWL_OFFSETS_HORAS` | `24,168` | Cuándo re-capturar notas top |
| `UMBRAL_INTERES` | `0.6` | Filtro 1 (antes de extraer) |
| `UMBRAL_VALE_HISTORIA` | `0.34` | Filtro 2 (historias de un solo medio) |
| `UMBRAL_FIEL` / `UMBRAL_CALIDAD` | `0.5` / `0.6` | Verificación de hechos / proposiciones |
| `RATIO_RECORTE` | `0.6` | Una recaptura más corta que esto (o más larga que su inverso) es una captura recortada, no una edición |
| `UMBRAL_MISMA_PROPOSICION` | `0.5` | Jev: una proposición nueva que repite otra (misma historia, o mismo tema en 14 días) se descarta |
| `SIM_MISMA_HISTORIA` / `SIM_DUDA_HISTORIA` | `0.75` / `0.45` | Agrupamiento contra la nota ancla de cada historia: ≥ misma → misma historia; entre ambos decide Jev (hasta 3 candidatas). Ver docs/decisiones/0020 |
| `ASENTADA_HORAS` | `24` | Desde la primera nota: después, las notas nuevas solo suman procedencia |

## Páginas

`/` hoy (`/archivo/` redirige) · `/archivo/AAAA/M/D/` día · `/h/<slug>/` historia ·
`/e/<id>/<slug>/` entidad · `/cambios/` notas editadas · `/medios/<slug>/` ·
`/buscar/?q=`

## Tests

```bash
poetry run pytest archivo
```

Todos los proveedores tienen versión `Fake` (ver `archivo/tests/test_pipeline.py`).

## Para máquinas

`/llms.txt`, `/feed.xml` y `/cambios/feed.xml` (Atom), `/h/<slug>.md` y
`.json`, `/datos/*.csv` y `hechos.jsonl`, JSON-LD en cada página
(`archivo/estructurados.py`). Licencia CC BY 4.0 para lo que produce
memoria.uy; nunca el cuerpo de las notas
([0015](../docs/decisiones/0015-politica-de-ia-y-licencia.md)).
La votación de una historia vive en `/h/<slug>/opinar/` (HTMX) para que la
página no dependa de la sesión y se pueda cachear.
