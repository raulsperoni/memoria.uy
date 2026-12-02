# 0020 — Una historia tiene ancla y se asienta

*Fecha: 2026-12-02 · Estado: vigente · Commits: c1e4ad8*

## Decisión

Una historia sigue siendo un hecho. Lo que cambia es que ahora tiene una
identidad fija:

- **Ancla.** La primera nota de la historia es su ancla y no cambia. Una nota
  nueva entra si se parece a la ancla (coseno ≥ 0,75), o si está en la zona
  de duda (0,45–0,75) y Jev dice que cuenta el mismo hecho que la ancla.
  Antes se comparaba con un promedio de todas las notas y Jev miraba la nota
  más nueva. La fusión de historias duplicadas compara anclas.
- **Se asienta.** A las 24 h de la primera nota, o de que la historia se
  creó si la nota llegó tarde (`ASENTADA_HORAS`), una nota
  nueva ya no reescribe título, resumen ni hechos. Solo se suma como fuente
  de los hechos que respalda. Antes de eso, el LLM lee una nota por medio,
  la más parecida a la ancla (antes, la más larga).
- **La frase guarda su contexto.** Al publicarse, cada frase guarda el título
  y los hechos de los que salió (`Proposicion.contexto`). El juego muestra
  eso. Una frase sin hechos que la respalden no se publica.
- **Ranking por cobertura reciente.** La portada y el armado de la jornada
  cuentan los medios con una nota en las últimas 48 h, no todos los que tuvo
  la historia. La jornada solo toma frases creadas en esas 48 h.

No hay edad máxima: la ancla ya acota la historia. No se agregó una capa de
«temas» encima de las historias.

## Por qué

El 2 de diciembre la portada abría con «El PIT-CNT pierde… BPS»: 65 notas
desde el 21/11 y, en las últimas 48 h, una sola columna de un medio. Contaba
con los cinco medios que tuvo al principio.

Ese día el juego mostró «La interpelación parlamentaria es una herramienta
legítima para pedir cuentas a los ministros» con el contexto de Lorena
Roqueta. La historia de Roqueta había sumado, de a una nota, las de Orsi
sobre Roqueta, Orsi sobre sus ministros y Satdjian sobre la censura a
Lustemberg. Cada nota se parecía a la anterior, no a la primera. La frase
salió de la nota de Lustemberg. Después la historia se reprocesó, el título y
los hechos volvieron a ser de Roqueta y la frase quedó (estaba en la
jornada). La relación entre la frase y sus hechos existía, pero cada
reproceso borraba los hechos.

En 30 días, 273 de 305 historias duraron menos de un día; el modelo de «una
historia, un hecho» funciona. Comparadas con su primera nota, las notas de
historias coherentes quedan entre 0,57 y 0,91 (paros docentes, 7 días); las
que se colaron, entre 0,28 y 0,44. Ninguna nota quedó a 0,75 o más de la
ancla de otra historia, y la mayoría de las comparaciones con otras
historias cae entre 0,40 y 0,55: por eso el piso de duda sube de 0,40 a
0,45 y el umbral de 0,75 queda.

## Consecuencias

- `Historia.centroide` y `n_embeddings` se borraron; `Historia.ancla` los
  reemplaza. La migración pone como ancla la nota más vieja de cada historia
  y guarda el contexto de las frases que todavía tenían sus hechos. Las
  frases con votos que ya los habían perdido (57 de 85) muestran la historia
  como está, igual que antes.
- Una nota que sigue el tema pero cuenta otro hecho (Roqueta condenada,
  después de Roqueta electa) abre su propia historia. Es lo buscado.
- Una historia asentada no incorpora hechos nuevos de notas posteriores. Si
  el hecho es nuevo, Jev debería separarlo en otra historia.
- `procesar_historia(h, completa=True)` reescribe aunque esté asentada: lo
  usan `rehacer_historia` y la acción «Reprocesar» del admin.
- Si una fusión trae una ancla más vieja, la historia se reescribe entera en
  el siguiente proceso.
- `manage.py separar_historias` revisa cada nota contra la ancla con la
  misma regla y reagrupa las que no pertenecen. Sin `--aplicar` solo lista.
  Mueve nota por nota: si Jev o el LLM fallan, la nota se queda donde estaba.
  No toca historias cuya ancla no tiene embedding ni notas que no se pueden
  reagrupar (despublicadas, sin texto). Lista las frases con votos que no
  tienen contexto propio, para revisarlas a mano.
