# 0022 — Avisos verificados con Jev, vida máxima de historias, feeds y fichas

*Fecha: 2026-12-24 · Estado: vigente · Commits: 556dba5*

## Decisión

Cuatro ajustes de higiene sobre el pipeline de archivo tras revisar un mes de
datos reales en producción: las líneas repetidas de un medio pasan por Jev antes
de guardarse, las historias se cierran como máximo a los 7 días y confirman con
Jev (con fecha) si llega una nota más de 24 h después del ancla, el detector de
feeds busca `robots.txt` en la raíz del host aunque la home redirija por geo-IP,
y el buscador de fichas en Wikidata tolera cargos desactualizados y busca con
«Uruguay» si un nombre común se pierde entre homónimos extranjeros.

- **Líneas repetidas (`es_aviso_del_medio`).** `limpieza.py` confirma con Jev
  que cada línea candidata es plantilla del sitio (muro de pago, suscripción,
  cookies, tiempo de lectura) y no una cita o párrafo periodístico. `manage.py
  limpiar_textos --revisar-lineas` purga falsos positivos ya guardados.
- **Historias longevas (`MAX_VIDA_HISTORIA_HORAS = 168`).** Si una nota está a
  más de `ASENTADA_HORAS` del ancla, `pertenece()` deja de aceptar por coseno
  alto solo y pregunta a Jev `mismo_hecho` incluyendo la fecha de publicación.
  Además `cerrar_historias()` cierra toda historia abierta con más de 7 días de
  vida aunque siga recibiendo notas.
- **Feeds.** `detectar_feeds` deriva el origen (`scheme://netloc`) para pedir
  `/robots.txt` y rutas comunes, filtra `/comments/` y prioriza sitemaps
  directos sobre `sitemap-index`. Se precargan los feeds verificados de El
  Observador y Montevideo Portal en `medios_iniciales.py`.
- **Fichas Wikidata.** Se amplía el límite de búsqueda a 10 con reintento
  `"<nombre> Uruguay"`, se acepta a personas uruguayas cuya descripción mencione
  Uruguay aunque les falte `P27=Q77`, y se aclara en `misma_entidad` que
  Wikidata suele mantener cargos anteriores tras un cambio de gobierno.
- **Costos.** `LLMProcesador` y `LLMTonador` registran el costo reportado por
  LiteLLM en `UsoProveedor`; el resumen diario incluye `llm/tono` y el conteo de
  decisiones de Jev.

## Por qué

Al revisar producción el 24 de diciembre de 2026:

1. `Subrayado` había acumulado 171 líneas en `Medio.lineas_repetidas` —en su
   mayoría citas textuales de la interpelación a Lustemberg y párrafos de
   Inumet—, y `la diaria`, `Búsqueda` y `Telemundo` también tenían párrafos
   periodísticos reales marcados para borrar.
2. La historia `h659` (una alerta naranja de Inumet del 9 de diciembre) seguía
   abierta 15 días después con 44 notas: cada nueva alerta tenía coseno
   0,80–0,90 contra el ancla, entraba sin pasar por Jev y reiniciaba el reloj de
   cierre de 72 h.
3. Siete de doce medios activos llevaban cero notas históricas. El Observador
   redirige `/` a `/estados-unidos` desde Railway (EE.UU.), por lo que
   `detectar_feeds` pedía `/estados-unidos/robots.txt` (404) en vez de
   `/robots.txt`.
4. Solo el 10 % de las fichas de personas (41 de 412) tenía QID: ministros y
   senadores en ejercicio (Oddone, Alejandro Sánchez, Carlos Negro, Lubetkin,
   Lucía Etcheverry, Sebastián Da Silva, Javier García) quedaban afuera por
   cargos sin actualizar en Wikidata, falta de `P27` o exceso de homónimos.

## Consecuencias

- Cada línea candidata nueva hace una llamada a Jev (cacheada en `Decision`);
  las citas repetidas ya no se borran del texto.
- Las alertas recurrentes (clima, paros en fechas distintas) abren su propia
  historia en vez de acumularse indefinidamente en una abierta.
- El Observador y Montevideo Portal pasan a descubrir notas en producción (7 de
  12 medios activos; El País sigue bloqueado por WAF 403 y La Mañana no responde
  desde Railway).
- Las fichas sin asociar vuelven a evaluarse con el criterio actualizado y
  deberían subir su cobertura en personas públicas uruguayas.
