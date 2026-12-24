# 0021 — El juego se juega en la portada, y no se ofrece «entrar»

*Fecha: 2026-12-23 · Estado: vigente · Commits: 0647471*

## Decisión

La primera frase del día aparece lista para votar en la portada y las cinco se
juegan ahí; con el registro cerrado, el encabezado deja de ofrecer «entrar».

- `/hoy/` sigue igual.
- En la portada el «¿de qué se trata?» arranca cerrado y la explicación del
  sitio va debajo del juego, para que los botones entren en la pantalla de un
  celular.
- `/accounts/login/` sigue funcionando para quien ya tiene cuenta.

## Por qué

En una semana de diciembre de 2026, 38 visitas llegaron a la portada desde la
app de Facebook. Ninguna abrió el juego y diez fueron a «entrar», que con el
registro cerrado no lleva a nada. Votar nunca necesitó cuenta.

## Consecuencias

- La portada se cachea igual para todos, así que el juego se pide aparte con
  HTMX (`/hoy/portada/`), como «¿Qué pensás?» en las historias. Sin JS queda
  el enlace a `/hoy/`.
- Quien vota en la portada ve menos contexto antes de opinar.
- Es una prueba: se mide con la próxima tanda de visitas. Los pedidos a
  `/hoy/portada/` contra los votos dicen cuántos de los que ven la frase la
  votan.
