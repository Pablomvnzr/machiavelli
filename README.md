# Machiavelli

Bot de Discord para organizar las Node Wars de Auditore. Python 3.13 y SQLite local.

## Flujo de los integrantes

1. `/registro` abre un formulario que pide **solo el nombre de Familia**.
2. El nombre queda guardado inmediatamente. Después se puede elegir y guardar una clase main, o dejarla sin indicar. Volver a usar `/registro` permite actualizar el perfil.
3. En el anuncio, **Participar** abre una selección privada de rol y clase opcional. **Confirmar participación** guarda la inscripción.
4. **Rol** y **Clase (opcional)** permiten modificar la inscripción. La clase elegida para una guerra no cambia la clase main del perfil; si no se indica, se usa la main disponible.
5. **No participar** registra la ausencia, libera el cupo y promueve al primer usuario en espera del mismo rol.
6. **Ver lista** descarga el listado completo; los anuncios largos muestran un resumen.

Si alguien pulsa Participar sin perfil, se le ofrece el registro. Después debe volver a pulsar Participar.

## Flujo de administradores

`/nw crear` inicia un asistente privado en el canal donde se publicará el anuncio:

1. Seleccionar servidor: Balenos1/Serendia1 → T1; Edania1/Valencia1 → T2; Ulukita1/Calpheon1 → T3.
2. Indicar el número de jugadores requeridos (1–200).
3. Configurar cupos para CALLER, MAIN BALL, DEFENSA, ARTILLEROS y BANDERA (0–200 cada uno).
4. Revisar la vista previa y pulsar **Publicar anuncio**, o cancelar.

La suma de cupos debe coincidir con el total requerido. Un rol con cero cupos solo admite espera. Los comandos de administración requieren el permiso **Administrador** de Discord, comprobado también al usar el asistente.

`/nw cerrar numero:1` cierra las inscripciones de la guerra cuyo número aparece al pie del anuncio.

## Reglas de inscripción

- Una inscripción por miembro y guerra; perfiles separados por servidor Discord.
- Solo miembros que tengan el rol de Discord llamado exactamente `CALLER` pueden inscribirse como CALLER. Se comprueba al confirmar.
- Los cupos se asignan por orden de inscripción en cada rol; el excedente queda en espera.
- Cambiar de rol coloca al usuario al final de la cola del nuevo rol. Cambiar solo la clase no altera la prioridad.
- El contador principal muestra **confirmados / requeridos**; la espera y las ausencias aparecen por separado.
- Perfiles, guerras e inscripciones persisten en SQLite. Los botones de guerras abiertas se recuperan al reiniciar.
- Si Discord impide actualizar un anuncio, la inscripción se conserva y la actualización se reintenta cada minuto.

## Ejecutar localmente

```sh
cd /Users/pablo/Documents/Codex/machiavelli
source .venv/bin/activate
python -m pip install -r requirements.lock.txt
```

Crear un archivo `.env` local siguiendo los nombres de `.env.example`. Configurar `DISCORD_TOKEN` directamente en ese archivo, nunca en el chat ni en Git. `DISCORD_GUILD_ID` es opcional y permite registrar los comandos en un servidor de pruebas. Sin él se registran globalmente y su aparición puede tardar.

```sh
python -m machiavelli
```

La aplicación Discord debe estar instalada con los scopes `bot` y `applications.commands`. El bot necesita Ver canal, Enviar mensajes, Insertar enlaces y Adjuntar archivos. No necesita Administrador ni intents privilegiados.

La base se crea automáticamente en `data/machiavelli.db`; conservar ese archivo entre ejecuciones. Esta primera versión está pensada para **un único proceso del bot**.

## Verificación

```sh
python -m pytest -q
```

Las pruebas cubren registro, separación entre servidores, restricción CALLER, cupos, espera FIFO, bajas, cambios de rol, clics repetidos, concurrencia, persistencia, cierre y límites de componentes/anuncios de Discord.

Pendiente de validación en un servidor Discord real: publicación, permisos efectivos del canal, interacción de formularios/botones y recuperación de anuncios tras reiniciar. No se ha iniciado sesión con ningún token ni publicado anuncios reales.

Fuentes de referencia: [componentes de discord.py](https://discordpy.readthedocs.io/en/stable/interactions/api.html), [clases de Black Desert SA](https://www.sa.playblackdesert.com/es-MX/GameInfo/Class/Main). Los tiers siguen la configuración indicada para Auditore.
