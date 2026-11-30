# 0019 — Notas editadas: se comparan oraciones y Jev dice qué tipo de cambio es

*Fecha: 2026-11-30 · Estado: vigente · Commits: 1c4373e, 31c4499*

## Decisión

Una nota editada se compara oración por oración, no palabra por palabra.
No se registra un cambio si solo cambian mayúsculas, puntuación, comillas,
erratas, números en letras («seis» → «6»), siglas («Frente Amplio» → «FA»)
o el «En vivo» del titular. Tampoco cuentan los titulares de otras notas,
los avisos del muro de pago ni los cortes distintos de una captura parcial.
Jev ya no responde «¿cambia el sentido?». Ahora elige el tipo de cambio:
cambia un dato, agrega información, quita información, cambia el enfoque o
es menor. Los menores no se muestran salvo que se pidan. Ajusta
[0012](0012-notas-editadas-sin-ruido.md).

## Por qué

Del 24 al 30 de noviembre se registraron 100 cambios y unos 15 eran
ediciones con sustancia. Después de 0012 y de la limpieza de avisos de cada
medio, seguía siendo así: de los 54 cambios desde el 26/11, unos 10 servían.
El resto:

- Unos 40 eran de estilo: comas, mayúsculas, «Otro Camino», «INADIS» → «Inadis».
- Unos 25 eran trozos de la diaria. Detrás del muro de pago la diaria
  muestra partes sueltas de la nota con «…», y cada captura corta en otro
  lado.
- Unos 12 eran titulares de otras notas de Subrayado. El filtro de 0012
  solo los reconoce si la otra nota está en el archivo, y la mayoría no
  estaba.

Jev recibía sueltas las palabras cambiadas, sin la oración. A los titulares
de Subrayado les daba de 0,7 a 0,9, así que eran los más visibles.

## Consecuencias

- Las reglas viven en `archivo/ediciones.py`.
- Un titular de otra nota se reconoce así: una línea entera, sin punto
  final y de hasta 30 palabras, que se agrega o se saca. Una nota cuyo
  intertítulo cambia de lugar no queda registrada, y está bien.
- En una captura parcial (aviso de muro de pago, o dos o más «…») solo
  cuentan las oraciones reescritas. Las que aparecen o desaparecen pueden
  estar fuera del adelanto.
- Una errata es una letra de diferencia, en palabras de 6 letras o más, con
  la misma inicial. Por eso «legal» → «ilegal», «exministro» → «ministro»,
  «once» → «doce» o «millones» → «billones» sí cuentan como edición. Cambiar
  una preposición o conjunción por otra («a» → «de», «y» → «o») también
  cuenta. Lo menor lo decide Jev.
- Los «(…)» de una cita no hacen parcial la captura, y el aviso del audio de
  la diaria tampoco.
- Una línea sin punto se toma como titular de otra nota solo si tiene entre 6
  y 30 palabras («Heridos: 40» sí cuenta).
- Una captura recortada con titular nuevo registra el cambio de titular,
  pero no pasa a ser la captura de referencia.
- Si Jev falla, el cambio no se guarda y el próximo tick lo reintenta.
- Si solo hay cambios de estilo, la versión nueva se guarda como última
  captura sin registrar un cambio.
- Cada `Cambio` guarda sus `oraciones` (antes, después y la oración previa
  como contexto). Las páginas muestran esas oraciones. El diff palabra por
  palabra queda en la página de cada cambio, plegado.
- `cambia_sentido` pasa a ser la probabilidad de que el cambio no sea menor.
  El CSV de datos abiertos conserva la columna y agrega `clase`.
- No se registra dos veces el mismo cambio en una nota. Antes pasaba cuando
  el titular cambiaba en una captura recortada.
- `manage.py revisar_cambios` aplica todo a los ya registrados. Saca el
  texto de las capturas guardadas en R2 y le pide a Jev la clase de los que
  quedan. Sin `--aplicar` no guarda ni llama a Jev.
- Costo: igual o menor. La clasificación reemplaza a la pregunta anterior
  (una llamada por cambio), y los filtros corren antes, así que hay menos
  llamadas.
