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

## Panel de información y calendario

Los comandos `/info`, `/guerra`, `/horarios` y `/boss` requieren permiso **Administrador**, independientemente del nombre del rol. La configuración es independiente para cada servidor.

- **`/info`**: ejecutarlo en el canal de texto donde se quiere el panel (cualquier nombre). Abre una vista previa privada; **Editar introducción** permite escribir hasta 700 caracteres y **Publicar / actualizar panel** publica el mensaje para todos. Si ya existe un panel, se actualiza el mismo mensaje en su canal original. Si se eliminó, se puede recrear ejecutando `/info` en el canal elegido. No necesita llamarse «información».
- **`/guerra`**: indica entre 0 y 20 gremios enemigos. Para cada uno se introduce `Nombre | horas restantes` (por ejemplo `Rival | 48`, o `Rival | 1.5`); cada guerra tiene su propio vencimiento, hasta un año. Hay vista previa y confirmación antes de reemplazar la lista. Indicar 0 pide confirmar que se quiten todas. Al vencer el plazo, deja de aparecer como guerra activa. Esto es un registro informativo, no declara ni termina guerras dentro del juego.
- **`/horarios`**: selecciona los días habituales y una única hora `HH:MM` para todos. El sábado, si se selecciona, se muestra como **Asedio**. Guarda la configuración una vez y vuelve a usar el comando cuando cambie. La hora se interpreta en `America/Santiago` y respeta sus cambios de horario; las fechas Discord se adaptan a cada lector. También se puede quitar el calendario con confirmación.
- **`/boss`**: indica la primera jornada como `viernes 21:00`, y opcionalmente otra jornada en un día distinto con su propia hora. Si la segunda queda vacía, se muestran dos rondas seguidas el mismo día; con dos días, se muestra una ronda por día. Escribe los nombres de los bosses, uno por línea, en el orden de cada ronda (hasta 10). Cada ronda recorre la lista completa; así cada boss tiene dos ejecuciones semanales. Se puede editar o quitar la programación con confirmación.

El panel incluye introducción, alianza de `/ally`, guerras activas con vencimientos, próximas jornadas semanales, enlaces a Node Wars futuras anunciadas y bosses con su orden. Los cambios se reflejan automáticamente, con comprobación cada 10 segundos; solo se edita el mensaje si cambió su contenido. Los contadores relativos son fechas de Discord. Los datos y el vínculo al mensaje sobreviven a reinicios. Las listas excepcionalmente largas se resumen para respetar los límites de Discord.

El calendario semanal no crea anuncios ni modifica sus inscripciones. Al crear o preparar una Node War, el formulario ofrece por defecto la próxima jornada y la hora del calendario; el administrador puede ajustar esa fecha para una excepción. Los anuncios ya publicados conservan su hora y pueden editarse con `/nw editar`.

Los borradores comprueban si otro administrador cambió la misma configuración antes de guardar. Los formularios no modifican el juego ni envían menciones masivas. Si Discord impide actualizar el panel, la configuración se conserva y se reintenta; un panel eliminado se recrea manualmente con `/info`.

## Rol temporal, avisos y ayuda

**`/ayuda`** muestra instrucciones privadas a cualquier integrante. Los administradores ven además los comandos de configuración.

Un administrador ejecuta **`/rolnode`**, selecciona un rol existente (por ejemplo `Participando`) y guarda. El bot necesita **Gestionar roles**, y su rol más alto debe estar por encima del elegido. El rol temporal debe ser exclusivo para esta función, sin asignaciones manuales ni permisos de administración o moderación, y distinto del rol CALLER. El asistente verifica estas condiciones; no crea roles ni modifica sus permisos. La configuración se guarda por servidor.

- Solo reciben el rol los inscritos **confirmados**. Los usuarios en espera no lo reciben hasta conseguir un cupo. Al salir, perder el cupo o finalizar manualmente la guerra, se retira. Si siguen confirmados en otra guerra activa, lo conservan.
- Al llegar al inicio **+1 hora en Node War** o **+2 horas en Asedio**, se retira automáticamente. Son plazos de limpieza del bot, no información del estado real del juego. La lista y el contador se mantienen hasta pulsar **Guerra finalizada**.
- Al crear o preparar el anuncio, se elige el tipo **Node War** o **Asedio** en el formulario. `/nw editar` permite cambiarlo junto con la fecha. Los anuncios anteriores se conservan como Node War; deben editarse si eran asedios. El calendario propone Asedio si su siguiente jornada es sábado.
- Se envían dos avisos en el canal del anuncio: **15 minutos antes** y **al inicio**. Se menciona el rol seleccionado solo si corresponde a los confirmados de esa guerra y se puede mencionar. Si el rol no es mencionable y el bot no tiene permiso para mencionarlo, o si el rol también incluye participantes de otras guerras, se menciona directamente a los confirmados de la guerra correspondiente, sin `@everyone`. Los usuarios pueden tener notificaciones silenciadas en Discord.
- Para usar la mención del rol, debe ser mencionable o el bot debe tener permiso para mencionarlo en el canal. Los recordatorios necesitan Ver canal y Enviar mensajes. Leer historial permite comprobar un envío cuya respuesta se haya perdido.
- Cambiar el rol con `/rolnode` retira las asignaciones gestionadas del rol anterior y asigna el nuevo. **Desactivar rol y avisos** pide confirmación, deja de avisar y retira los roles gestionados. No se modifican otros roles del miembro.

Los plazos se revisan cada 10 segundos, sujetos a disponibilidad de Discord y límites de su API. El bot debe estar encendido. Si se reinicia, recupera asignaciones y avisos desde SQLite: retira roles vencidos y no repite avisos ya confirmados. Un aviso previo pendiente solo se recupera antes del inicio; el de inicio se recupera hasta cinco minutos después, sin enviar avisos de guerras ya terminadas. Cuando no puede comprobarse si un aviso llegó, se evita repetir la mención y se registra la incidencia. Los errores de permisos se reintentan; `/rolnode` muestra los problemas de roles pendientes.

Los borradores y anuncios sin hora de inicio no reciben roles ni avisos: se debe definir la fecha con `/nw editar`. Los roles temporales no requieren Presence, Server Members ni Message Content: las operaciones consultan a cada miembro por ID.

## Ausencias

- Cualquier integrante puede ejecutar **`/ausencia`** sin registro previo. El bot pregunta cuántos días estará fuera: por ejemplo, **21 días = 3 semanas**. Admite entre 1 y 365 días desde ese momento, calculados como días de calendario en Chile. La respuesta es privada.
- Volver a usar `/ausencia` actualiza la duración **desde ahora**. Escribir **0** cancela el aviso si el integrante regresa antes. Solo puede gestionar su propia ausencia en ese servidor; los formularios antiguos no sobrescriben cambios posteriores.
- Los usuarios con permiso **Administrador** pueden ejecutar **`/ausencias`**. La lista privada muestra menciones de los miembros (sin notificar), duración anunciada, fecha de inicio, regreso previsto y tiempo restante. Tiene páginas de diez integrantes y botón para actualizar.
- Solo aparecen ausencias vigentes; al cumplirse la fecha desaparecen de la consulta automáticamente, incluso después de reiniciar el bot. La información persiste en SQLite y se mantiene separada por servidor.

Las ausencias son avisos para que los administradores conozcan la situación de cada integrante. No expulsan, bloquean inscripciones ni cancelan participaciones ya guardadas. Si alguien ya estaba inscrito y no asistirá, debe retirarse con **No participar** antes del cierre.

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
2. Indicar el tipo **Node War** o **Asedio**, el número de jugadores requeridos (1–200) y la fecha y hora de la guerra. Puedes escribir **Hoy 21:00**, **Mañana 21:00** o `DD/MM/AAAA HH:MM`. Si configuraste `/horarios`, basta con **Hoy** o **Mañana** para usar la hora común. La fecha se interpreta al enviar el formulario en hora de Chile continental (`America/Santiago`). El cierre se calcula automáticamente **30 minutos antes**, sin campo manual. La hora de la guerra aparece en el título; el cuerpo muestra también el cierre mediante fechas Discord adaptadas a la hora local de cada lector.
3. Configurar cupos para CALLER, MAIN BALL, DEFENSA, ARTILLEROS y BANDERA (0–200 cada uno).
4. Revisar la vista previa y pulsar **Publicar anuncio**, o cancelar.

La suma de cupos debe coincidir con el total requerido. Un rol con cero cupos solo admite espera. Los comandos de administración requieren el permiso **Administrador** de Discord, comprobado también al usar el asistente.

`/nw editar numero:1` abre un panel privado para editar el anuncio cuyo número aparece al pie:

- **Cambiar horarios:** formulario con la fecha y hora de la guerra, en hora de Chile. Cambiarla recalcula el cierre a 30 minutos antes. Una guerra cerrada sigue cerrada a menos que el administrador escriba `sí` en **Reabrir si está cerrada**; para reabrir, el nuevo inicio debe quedar a más de 30 minutos. No se puede quitar ni extender el cierre por separado.
- **Cambiar cupos por rol:** formulario con los cinco valores actuales. El total requerido se recalcula como su suma (1–200). Al reducir cupos, los últimos inscritos de ese rol pasan a espera; al aumentarlos, entran los primeros de la cola. Nadie pierde su inscripción, clase ni orden en la cola.

Cada formulario guarda solo los campos que edita y actualiza el mismo mensaje publicado, sin moverlo de canal. Se verifica el permiso Administrador al abrir y al guardar; no se pueden editar guerras de otro servidor. Si Discord falla al actualizar el mensaje, los cambios quedan guardados y se reintenta automáticamente.

`/nw cerrar numero:1` cierra las inscripciones del **Anuncio #1**, indicado al pie del mensaje. Cerrar las inscripciones no finaliza la guerra ni vacía sus participantes.

### Reutilizar el mismo anuncio

1. Al terminar la guerra, un administrador pulsa **Guerra finalizada** y confirma en un mensaje privado. Cancelar mantiene la guerra intacta.
2. Se guarda una copia de los horarios, cupos y participantes anteriores en el historial local. Se vacían todas las inscripciones, incluidas espera y ausencias; las clases main guardadas permanecen.
3. El contador del panel avanza una sola vez (Guerra #1 → Guerra #2). El mensaje queda pendiente de preparación, con roles vacíos y el botón **Preparar guerra**.
4. El administrador pulsa **Preparar guerra** y elige servidor, fecha/hora de guerra y cupos (el cierre se calcula automáticamente) mediante el mismo asistente. Al confirmar, se actualiza **ese mismo mensaje en ese mismo canal**, con las inscripciones abiertas si aún no llegó el cierre. No hace falta repetir `/nw crear`.

El número de **Guerra** cuenta las rondas de cada panel; el número de **Anuncio** es fijo y se usa en `/nw editar` y `/nw cerrar`. Varios paneles tienen contadores independientes. Los botones de finalizar y preparar son visibles para todos, pero solo funcionan para usuarios con permiso Administrador. Se comprueba ese permiso nuevamente al confirmar.

El estado pendiente de preparación y el contador sobreviven a reinicios. Los formularios y botones de una ronda anterior no pueden modificar la siguiente. El historial se conserva en la tabla local `war_history`; por ahora no tiene comando de consulta en Discord. Los anuncios existentes empiezan en Guerra #1 y conservan sus inscritos; su hora se puede añadir con `/nw editar`.

## Reglas de inscripción

- Una inscripción por miembro y guerra; perfiles separados por servidor Discord.
- Solo miembros que tengan el rol de caller configurado para ese servidor pueden inscribirse como CALLER. Se comprueba al confirmar; sin setup se usa el nombre exacto `CALLER`.
- Los cupos se asignan por orden de inscripción en cada rol; el excedente queda en espera.
- Cambiar de rol coloca al usuario al final de la cola del nuevo rol. Cambiar solo la clase no altera la prioridad.
- El contador principal muestra **confirmados / requeridos**; la espera y las ausencias aparecen por separado.
- Perfiles, guerras, horarios, contador e inscripciones persisten en SQLite. Al reiniciar se cierran las guerras cuyo plazo venció y se recuperan los botones, incluido Ver lista para guerras cerradas. Las bases anteriores se actualizan sin borrar inscripciones.
- El cierre siempre es `inicio − 30 minutos`, incluso si cae el día anterior. Si se crea, prepara o adelanta una guerra hasta quedar a 30 minutos o menos, las inscripciones ya quedan cerradas. Los anuncios anteriores con fecha de inicio se adaptan automáticamente; si un anuncio antiguo aún no tiene fecha, hay que añadirla con `/nw editar`.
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
