# 0023 — Uso humano por día, solo totales

*Fecha: 2026-12-27 · Estado: vigente · Commits: d016183, 1f74f5a*

## Decisión

Contamos cuántas personas entran por día y cuántas ya habían entrado otro
día. Se guarda solo el total del día: ni IP, ni identificador, ni páginas.

- El navegador avisa una vez por día, recién cuando alguien toca, hace clic,
  usa la rueda o el teclado.
- Si vuelve o no lo sabe el navegador, que guarda la fecha de su última
  visita. Nos manda sí o no, nunca la fecha.
- El mismo aviso va a Umami como evento «persona» (vuelve: sí o no), para ver
  de dónde viene esa gente y qué páginas mira.
- Los que juegan y terminan salen de los votos que ya guardamos.
- Todo va en el resumen diario para staff, con los últimos siete días. El
  staff con sesión iniciada no se cuenta.

## Por qué

Los registros del servidor no sirven para saber si alguien vuelve: en una
semana de diciembre de 2026 hubo unos 130.000 pedidos y detrás unas 120
personas. Muchos bots se hacen pasar por navegadores, y la IP de un celular
cambia. Hace falta una base antes de probar el mail diario.

## Consecuencias

- Es una aproximación. Quien usa dos navegadores cuenta dos veces, quien borra
  los datos del navegador parece nuevo y quien entra y no toca nada no cuenta.
- Un bot que simule toques puede colarse. Hay un límite de avisos por IP.
- Los totales propios y los de Umami no van a coincidir: hay bloqueadores que
  frenan a Umami, y al staff solo lo descarta nuestro conteo.
- «Vuelven» arranca en cero: nadie tiene fecha guardada el primer día.
