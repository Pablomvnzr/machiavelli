# Machiavelli

Bot de Discord para organizar Node Wars en múltiples servidores. Python 3.13 y SQLite local.

## Configuración por servidor

Un administrador ejecuta **`/m setup`** y elige:

- El canal de texto donde se publicarán los nuevos anuncios de Node War.
- El rol de Discord autorizado para ocupar el puesto CALLER (puede tener cualquier nombre).

Al guardar, el bot comprueba que puede ver el canal, enviar mensajes, insertar enlaces y adjuntar archivos. No crea ni modifica canales o roles. Se puede repetir el comando para cambiar la configuración. Los anuncios anteriores conservan su canal; el rol autorizado se comprueba con la configuración vigente en cada nueva inscripción o cambio.

La configuración persiste por ID de servidor. Los perfiles y guerras de un servidor no se comparten con otro. El rol se guarda por ID, por lo que renombrarlo no rompe la configuración. Si se elimina el rol o canal, hay que seleccionar su reemplazo en `/m setup`.

Para mantener la compatibilidad con servidores que aún no ejecutaron setup, los anuncios se publican en el canal del comando y se acepta el rol llamado exactamente `CALLER`.

Los comandos se registran globalmente para poder usarlos al instalar Machiavelli en otros servidores. Discord puede tardar en mostrarlos; reiniciar el cliente puede ayudar a renovar la lista.

## Alianza informativa

Cualquier usuario con permiso **Administrador** puede ejecutar `/ally`:

1. Indicar cuántos gremios participan, incluyendo el propio (2–20).
2. Ingresar sus nombres, con el gremio propio en primer lugar. Se muestran hasta cinco campos por formulario; para cantidades mayores, el asistente ofrece continuar.
3. Revisar y pulsar **Guardar alianza**. Los nombres deben ser distintos y tener entre 1 y 64 caracteres.

Volver a ejecutar `/ally` muestra la alianza guardada y permite editarla o disolverla con confirmación. El asistente y la consulta son privados para el administrador. La configuración persiste por servidor y no cambia las Node Wars, los cupos, los roles ni las inscripciones. No se publica ningún anuncio automáticamente. Los borradores se guardan solo al confirmar; si otro administrador cambia la alianza mientras tanto, se pide abrir `/ally` nuevamente para evitar sobrescribirlo.

## Flujo de los integrantes

1. Puedes inscribirte directamente con **Participar**, sin registro previo ni nombre de Familia.
2. `/registro` abre una selección privada de **clase main opcional**. Permite elegirla, cambiarla o borrarla con **Sin clase main**.
3. **Participar** abre una selección privada de rol y clase opcional. **Confirmar participación** guarda la inscripción.
4. **Rol** y **Clase (opcional)** permiten modificar la inscripción. La clase elegida para una guerra no cambia la clase main del perfil; si no se indica, se usa la main disponible. Si tampoco hay main, se participa sin clase indicada.
5. **No participar** registra la ausencia, libera el cupo y promueve al primer usuario en espera del mismo rol.
6. **Ver lista** muestra el listado completo en páginas privadas dentro de Discord; los anuncios largos muestran un resumen. Los confirmados, quienes esperan y quienes no participan aparecen como menciones `@usuario`, sin notificaciones.

La actualización elimina el campo Familia de los perfiles actuales y conserva las clases main, las inscripciones y la separación por servidor. Los registros históricos de guerras anteriores se mantienen tal como fueron archivados.

## Flujo de administradores

`/nw crear` inicia un asistente privado. El anuncio se publicará en el canal elegido con `/m setup` (o en el canal actual si aún no hay configuración):

1. Seleccionar servidor: Balenos1/Serendia1 → T1; Edania1/Valencia1 → T2; Ulukita1/Calpheon1 → T3.
2. Indicar el número de jugadores requeridos (1–200), la fecha y hora de la guerra (obligatoria) y la fecha y hora de cierre (opcional). Formato: `DD/MM/AAAA HH:MM`, en hora de Chile continental (`America/Santiago`). Dejar el cierre vacío mantiene el cierre manual. La hora de la guerra aparece en el título, identificada como hora de Chile; en el cuerpo, las fechas de Discord se adaptan a la hora local de cada lector. El cierre no puede ser posterior al inicio de la guerra.
3. Configurar cupos para CALLER, MAIN BALL, DEFENSA, ARTILLEROS y BANDERA (0–200 cada uno).
4. Revisar la vista previa y pulsar **Publicar anuncio**, o cancelar.

La suma de cupos debe coincidir con el total requerido. Un rol con cero cupos solo admite espera. Los comandos de administración requieren el permiso **Administrador** de Discord, comprobado también al usar el asistente.

`/nw editar numero:1` abre un panel privado para editar el anuncio cuyo número aparece al pie:

- **Cambiar horarios:** formulario con la fecha y hora de la guerra y del cierre, en hora de Chile. Dejar el cierre vacío elimina el cierre automático. Una guerra cerrada sigue cerrada a menos que el administrador escriba `sí` en **Reabrir si está cerrada**; para reabrir debe elegir una fecha futura o dejar el cierre vacío.
- **Cambiar cupos por rol:** formulario con los cinco valores actuales. El total requerido se recalcula como su suma (1–200). Al reducir cupos, los últimos inscritos de ese rol pasan a espera; al aumentarlos, entran los primeros de la cola. Nadie pierde su inscripción, clase ni orden en la cola.

Cada formulario guarda solo los campos que edita y actualiza el mismo mensaje publicado, sin moverlo de canal. Se verifica el permiso Administrador al abrir y al guardar; no se pueden editar guerras de otro servidor. Si Discord falla al actualizar el mensaje, los cambios quedan guardados y se reintenta automáticamente.

`/nw cerrar numero:1` cierra las inscripciones del **Anuncio #1**, indicado al pie del mensaje. Cerrar las inscripciones no finaliza la guerra ni vacía sus participantes.

### Reutilizar el mismo anuncio

1. Al terminar la guerra, un administrador pulsa **Guerra finalizada** y confirma en un mensaje privado. Cancelar mantiene la guerra intacta.
2. Se guarda una copia de los horarios, cupos y participantes anteriores en el historial local. Se vacían todas las inscripciones, incluidas espera y ausencias; las clases main guardadas permanecen.
3. El contador del panel avanza una sola vez (Guerra #1 → Guerra #2). El mensaje queda pendiente de preparación, con roles vacíos y el botón **Preparar guerra**.
4. El administrador pulsa **Preparar guerra** y elige servidor, fecha/hora de guerra, cierre y cupos mediante el mismo asistente. Al confirmar, se actualiza **ese mismo mensaje en ese mismo canal**, con las inscripciones abiertas. No hace falta repetir `/nw crear`.

El número de **Guerra** cuenta las rondas de cada panel; el número de **Anuncio** es fijo y se usa en `/nw editar` y `/nw cerrar`. Varios paneles tienen contadores independientes. Los botones de finalizar y preparar son visibles para todos, pero solo funcionan para usuarios con permiso Administrador. Se comprueba ese permiso nuevamente al confirmar.

El estado pendiente de preparación y el contador sobreviven a reinicios. Los formularios y botones de una ronda anterior no pueden modificar la siguiente. El historial se conserva en la tabla local `war_history`; por ahora no tiene comando de consulta en Discord. Los anuncios existentes empiezan en Guerra #1 y conservan sus inscritos; su hora se puede añadir con `/nw editar`.

## Reglas de inscripción

- Una inscripción por miembro y guerra; perfiles separados por servidor Discord.
- Solo miembros que tengan el rol de caller configurado para ese servidor pueden inscribirse como CALLER. Se comprueba al confirmar; sin setup se usa el nombre exacto `CALLER`.
- Los cupos se asignan por orden de inscripción en cada rol; el excedente queda en espera.
- Cambiar de rol coloca al usuario al final de la cola del nuevo rol. Cambiar solo la clase no altera la prioridad.
- El contador principal muestra **confirmados / requeridos**; la espera y las ausencias aparecen por separado.
- Perfiles, guerras, horarios, contador e inscripciones persisten en SQLite. Al reiniciar se cierran las guerras cuyo plazo venció y se recuperan los botones, incluido Ver lista para guerras cerradas. Las bases anteriores se actualizan sin borrar inscripciones.
- Al cumplirse la fecha de cierre se bloquean nuevas inscripciones, cambios de rol/clase y bajas, incluso desde formularios abiertos previamente. El anuncio se actualiza en la siguiente comprobación (cada 10 segundos, sujeto a disponibilidad y límites de Discord). Si el bot está apagado, el cierre se refleja al volver a iniciarlo.
- Las fechas pasadas, inválidas o ambiguas por cambio de horario se rechazan. También se vuelve a validar la fecha al publicar un borrador.
- Si Discord impide actualizar un anuncio, la inscripción se conserva y la actualización se reintenta cada 10 segundos.

## Ejecutar localmente

```sh
cd /Users/pablo/Documents/Codex/machiavelli
source .venv/bin/activate
python -m pip install -r requirements.lock.txt
```

Crear un archivo `.env` local siguiendo los nombres de `.env.example`. Configurar `DISCORD_TOKEN` directamente en ese archivo, nunca en el chat ni en Git. `DISCORD_GUILD_ID` es opcional y ahora solo identifica el antiguo servidor de pruebas: al iniciar se retiran allí los comandos locales antiguos para evitar duplicados con los globales. No limita en qué servidores funciona el bot.

```sh
python -m machiavelli
```

La aplicación Discord debe estar instalada con los scopes `bot` y `applications.commands`. El bot necesita Ver canal, Enviar mensajes, Insertar enlaces y Adjuntar archivos. La implementación actual no requiere el permiso Administrador para el bot. Usa `discord.Intents.default()`, que no solicita Presence, Server Members ni Message Content.

Configuración reportada como funcional en Auditore (19 de diciembre de 2026): el propietario activó **Presence Intent**, **Server Members Intent** y **Message Content Intent** en el Developer Portal y confirmó que los comandos comenzaron a funcionar. Esta observación no demuestra que esos intents fueran la causa del bloqueo: los tres siguen desactivados en el cliente Python. Se conserva la configuración del portal; no se amplían los intents solicitados por el código.

La base se crea automáticamente en `data/machiavelli.db`; conservar ese archivo entre ejecuciones. Esta primera versión está pensada para **un único proceso del bot**.

## Verificación

```sh
python -m pytest -q
```

Las pruebas cubren registro, separación entre servidores, restricción CALLER, cupos, espera FIFO, bajas, cambios de rol, clics repetidos, concurrencia, persistencia, cierre, edición, migración, historial, reutilización del mismo anuncio, protección frente a formularios de rondas anteriores y límites de componentes/anuncios de Discord.

Pendiente de validación en un servidor Discord real: publicación, permisos efectivos del canal, interacción de formularios/botones y recuperación de anuncios tras reiniciar. El bot ya se ha conectado al servidor de desarrollo. Las pruebas de interfaz siguen requiriendo interacción manual en Discord.

Fuentes de referencia: [componentes de discord.py](https://discordpy.readthedocs.io/en/stable/interactions/api.html), [clases de Black Desert SA](https://www.sa.playblackdesert.com/es-MX/GameInfo/Class/Main). Los tiers siguen la configuración indicada para Auditore.
