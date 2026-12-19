import asyncio
import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo
from collections import defaultdict

import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

from .domain import CLASSES, ROLES, SERVERS, Store, validate, parse_deadline, is_closed

log = logging.getLogger(__name__)


async def feedback(interaction, message):
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


def is_admin(interaction):
    # Discord calcula este permiso sumando todos los roles del miembro.
    return interaction.guild_id is not None and interaction.permissions.administrator


def require_admin(interaction):
    if not is_admin(interaction):
        raise app_commands.MissingPermissions(['administrator'])
    return True


def is_caller(member, role_id=None):
    return isinstance(member, discord.Member) and any(
        r.id == role_id if role_id is not None else r.name == 'CALLER'
        for r in member.roles)


def announcement_channel(guild, channel_id):
    channel = guild.get_channel(channel_id)
    if not isinstance(channel, discord.TextChannel):
        raise ValueError('El canal de anuncios ya no existe o no es un canal de texto. Revisa /m setup.')
    member = guild.me
    if member is None:
        raise ValueError('No se pudo comprobar el acceso del bot. Inténtalo de nuevo.')
    permissions = channel.permissions_for(member)
    required = {'view_channel': 'Ver canal', 'send_messages': 'Enviar mensajes',
                'embed_links': 'Insertar enlaces', 'attach_files': 'Adjuntar archivos'}
    missing = [label for attr, label in required.items() if not getattr(permissions, attr)]
    if missing:
        raise ValueError('Al bot le faltan permisos en el canal elegido: ' + ', '.join(missing))
    return channel


def clean(value):
    return discord.utils.escape_mentions(discord.utils.escape_markdown(value))


def summarize_lines(lines, limit=800):
    if not lines:
        return 'Sin inscritos'
    result = []
    suffix = '… Consulta «Ver lista» para ver todos.'
    for line in lines:
        if len('\n'.join([*result, line])) > limit - len(suffix) - 1:
            result.append(suffix)
            break
        result.append(line)
    return '\n'.join(result)


def announcement(event):
    entries = event['signups']
    confirmed = sum(r['status'] == 'yes' for r in entries)
    waiting = sum(r['status'] == 'waiting' for r in entries)
    embed = discord.Embed(title=f"Node War · {event['server']} · {SERVERS[event['server']]}",
                          description=f"**Participantes: {confirmed}/{event['required']}**\nEn espera: {waiting}",
                          color=discord.Color.dark_red() if is_closed(event) else discord.Color.gold())
    if event.get('closes_at') is not None:
        stamp = event['closes_at']
        embed.description += f'\nCierre de inscripciones: <t:{stamp}:F> (<t:{stamp}:R>)'
    for role in ROLES:
        rows = [r for r in entries if r['role'] == role]
        yes = [r for r in rows if r['status'] == 'yes']
        wait = [r for r in rows if r['status'] == 'waiting']
        lines = []
        for r in yes:
            cls = r['class'] or r['main']
            lines.append(f"• <@{r['user']}>" + (f" — {clean(cls)}" if cls else ''))
        if wait:
            lines.append('**En espera:**')
            lines.extend(f"• <@{r['user']}>" for r in wait)
        value = summarize_lines(lines)
        embed.add_field(name=f"{role} · {len(yes)}/{event['caps'][role]}", value=value, inline=False)
    absent = [r for r in entries if r['status'] == 'no']
    embed.add_field(name=f'No participan · {len(absent)}',
                    value=summarize_lines([f"<@{r['user']}>" for r in absent], 700) if absent else 'Sin respuestas', inline=False)
    embed.set_footer(text=f"Guerra #{event['id']} · " + ('Cerrada' if is_closed(event) else 'Cupos por orden de inscripción · Clase opcional'))
    return embed


class SafeView(discord.ui.View):
    async def on_error(self, interaction, error, item):
        if isinstance(error, ValueError):
            await feedback(interaction, str(error))
        else:
            log.exception('Error de interacción', exc_info=error)
            await feedback(interaction, 'No se pudo completar la operación. Inténtalo de nuevo.')


class SafeModal(discord.ui.Modal):
    async def on_error(self, interaction, error):
        if isinstance(error, ValueError):
            await feedback(interaction, str(error))
        else:
            log.exception('Error de formulario', exc_info=error)
            await feedback(interaction, 'No se pudo guardar el formulario. Inténtalo de nuevo.')


class PrivateView(SafeView):
    def __init__(self, owner, admin=False):
        super().__init__(timeout=900)
        self.owner, self.admin = owner, admin

    async def interaction_check(self, interaction):
        if interaction.user.id != self.owner or (self.admin and not is_admin(interaction)):
            await feedback(interaction, 'No tienes permiso para usar este asistente.')
            return False
        return True


class SetupChannel(discord.ui.ChannelSelect):
    def __init__(self):
        super().__init__(placeholder='Canal para los anuncios de Node War',
                         channel_types=[discord.ChannelType.text], row=0)

    async def callback(self, interaction):
        self.view.channel_id = self.values[0].id
        await interaction.response.edit_message(content=self.view.summary(), view=self.view)


class SetupCaller(discord.ui.RoleSelect):
    def __init__(self):
        super().__init__(placeholder='Rol de Discord autorizado como CALLER', row=1)

    async def callback(self, interaction):
        self.view.role_id = self.values[0].id
        await interaction.response.edit_message(content=self.view.summary(), view=self.view)


class SetupView(PrivateView):
    def __init__(self, bot, owner, config=None):
        super().__init__(owner, admin=True)
        self.bot = bot
        self.channel_id = config['channel'] if config else None
        self.role_id = config['caller_role'] if config else None
        self.add_item(SetupChannel())
        self.add_item(SetupCaller())

    def summary(self):
        channel = f'<#{self.channel_id}>' if self.channel_id else 'sin elegir'
        role = f'<@&{self.role_id}>' if self.role_id else 'sin elegir'
        return (f'**¿En qué canal se organizarán las guerras de nodos?**\n'
                'Selecciona un canal de texto en la primera lista y el rol de caller en la segunda.\n'
                f'Canal de anuncios: {channel}\nRol autorizado como CALLER: {role}\n'
                'Elige ambos y pulsa Guardar. Puedes repetir /m setup para cambiarlos. '
                'Los anuncios existentes conservarán su canal.')

    @discord.ui.button(label='Guardar configuración', style=discord.ButtonStyle.success, row=2)
    async def save(self, interaction, button):
        if not is_admin(interaction):
            raise ValueError('Solo administradores pueden configurar Machiavelli.')
        if not self.channel_id or not self.role_id:
            raise ValueError('Selecciona un canal y un rol antes de guardar.')
        announcement_channel(interaction.guild, self.channel_id)
        role = interaction.guild.get_role(self.role_id)
        if role is None or role.is_default() or role.managed:
            raise ValueError('Selecciona un rol existente para personas; no @everyone ni un rol de integración.')
        await self.bot.store.configure(interaction.guild_id, self.channel_id, self.role_id)
        await interaction.response.edit_message(
            content=f'Configuración guardada. Los nuevos anuncios irán a <#{self.channel_id}>. '
                    f'El rol <@&{self.role_id}> habilita el puesto CALLER. Ya puedes usar /nw crear.', view=None)
        self.stop()

    @discord.ui.button(label='Cancelar', row=2)
    async def cancel(self, interaction, button):
        await interaction.response.edit_message(content='Configuración cancelada. No se guardaron cambios.', view=None)
        self.stop()


class ClassSelect(discord.ui.Select):
    def __init__(self, classes, row):
        super().__init__(placeholder=f'Clase opcional ({classes[0]}–{classes[-1]})', row=row,
                         options=[discord.SelectOption(label=c, value=c) for c in classes])

    async def callback(self, interaction):
        self.view.class_name = self.values[0]
        await interaction.response.edit_message(content=self.view.summary(), view=self.view)


def class_selects(view, first_row=0):
    view.add_item(ClassSelect(CLASSES[:20], first_row))
    view.add_item(ClassSelect(CLASSES[20:], first_row + 1))


class ProfileClasses(PrivateView):
    def __init__(self, bot, owner, family, main):
        super().__init__(owner)
        self.bot, self.family, self.class_name = bot, family, main
        class_selects(self)

    def summary(self):
        return f'Familia **{clean(self.family)}** registrada. Clase main: **{self.class_name or "sin indicar"}**. Puedes elegir una clase y guardarla, o terminar aquí.'

    @discord.ui.button(label='Guardar clase main', row=2, style=discord.ButtonStyle.primary)
    async def save(self, interaction, button):
        await self.bot.store.register(interaction.guild_id, interaction.user.id, self.family, self.class_name)
        self.bot.dirty.update(e['id'] for e in await self.bot.store.wars() if e['guild'] == interaction.guild_id)
        await interaction.response.edit_message(content='Perfil guardado. Ya puedes inscribirte en una Node War.', view=None)
        self.stop()

    @discord.ui.button(label='Sin clase main', row=2)
    async def clear(self, interaction, button):
        self.class_name = None
        await self.save.callback(interaction)


class RegisterModal(SafeModal, title='Registro de Familia'):
    family = discord.ui.TextInput(label='Nombre de Familia', min_length=1, max_length=32)

    def __init__(self, bot, profile):
        super().__init__()
        self.bot, self.profile = bot, profile
        if profile:
            self.family.default = profile['family']

    async def on_submit(self, interaction):
        main = self.profile['main'] if self.profile else None
        await self.bot.store.register(interaction.guild_id, interaction.user.id, self.family.value, main)
        self.bot.dirty.update(e['id'] for e in await self.bot.store.wars() if e['guild'] == interaction.guild_id)
        view = ProfileClasses(self.bot, interaction.user.id, self.family.value.strip(), main)
        await interaction.response.send_message(view.summary(), view=view, ephemeral=True)


class RoleSelect(discord.ui.Select):
    def __init__(self):
        super().__init__(placeholder='Elige tu rol para esta guerra', row=0,
                         options=[discord.SelectOption(label=r) for r in ROLES])

    async def callback(self, interaction):
        if self.values[0] == 'CALLER' and not await self.view.bot.can_call(interaction):
            await feedback(interaction, 'Necesitas el rol de caller configurado para este servidor.')
            return
        self.view.role = self.values[0]
        await interaction.response.edit_message(content=self.view.summary(), view=self.view)


class SignupView(PrivateView):
    def __init__(self, bot, owner, war, main, current=None):
        super().__init__(owner)
        self.bot, self.war, self.main = bot, war, main
        self.role = current['role'] if current else None
        self.class_name = current['class'] if current else None
        self.add_item(RoleSelect())
        class_selects(self, 1)

    def summary(self):
        return f'Rol: **{self.role or "elige uno"}** · Clase: **{self.class_name or self.main or "sin indicar"}**. Confirma para inscribirte o cambiar tu inscripción.'

    @discord.ui.button(label='Confirmar participación', row=3, style=discord.ButtonStyle.success)
    async def confirm(self, interaction, button):
        if self.role is None:
            await feedback(interaction, 'Elige un rol antes de confirmar.')
            return
        await interaction.response.defer(ephemeral=True)
        async with self.bot.war_locks[self.war]:
            status = await self.bot.store.respond(self.war, interaction.guild_id, interaction.user.id,
                                                  self.role, self.class_name, await self.bot.can_call(interaction))
            updated = await self.bot.refresh(self.war)
        message = 'Inscripción confirmada.' if status == 'yes' else 'Quedaste en espera. Entrarás automáticamente cuando haya cupo en tu rol.'
        if not updated:
            message += ' El anuncio se actualizará cuando Discord vuelva a permitirlo.'
        await interaction.edit_original_response(content=message, view=None)
        self.stop()

    @discord.ui.button(label='Usar clase main / ninguna', row=3)
    async def clear(self, interaction, button):
        self.class_name = None
        await interaction.response.edit_message(content=self.summary(), view=self)


class WarView(SafeView):
    def __init__(self, bot, war, closed=False):
        super().__init__(timeout=None)
        self.bot, self.war = bot, war
        for item in self.children:
            item.custom_id = f'nw:{war}:{item.custom_id}'
            item.disabled = closed and item.custom_id.rsplit(':', 1)[-1] != 'list'

    @discord.ui.button(label='Participar', style=discord.ButtonStyle.success, custom_id='join')
    async def join(self, interaction, button):
        profile = await self.bot.store.profile(interaction.guild_id, interaction.user.id)
        if not profile:
            await interaction.response.send_modal(RegisterModal(self.bot, None))
            return
        event = await self.bot.store.snapshot(self.war)
        if is_closed(event):
            raise ValueError('Esta guerra está cerrada.')
        current = next((r for r in event['signups'] if r['user'] == interaction.user.id and r['status'] != 'no'), None)
        view = SignupView(self.bot, interaction.user.id, self.war, profile['main'], current)
        await interaction.response.send_message(view.summary(), view=view, ephemeral=True)

    @discord.ui.button(label='No participar', style=discord.ButtonStyle.danger, custom_id='leave')
    async def leave(self, interaction, button):
        await interaction.response.defer(ephemeral=True)
        async with self.bot.war_locks[self.war]:
            await self.bot.store.respond(self.war, interaction.guild_id, interaction.user.id)
            updated = await self.bot.refresh(self.war)
        await feedback(interaction, 'Registrado: no participas. Tu cupo queda libre.' + ('' if updated else ' Actualización del anuncio pendiente.'))

    @discord.ui.button(label='Clase (opcional)', custom_id='class')
    async def change_class(self, interaction, button):
        await self.join.callback(interaction)

    @discord.ui.button(label='Rol', custom_id='role')
    async def change_role(self, interaction, button):
        await self.join.callback(interaction)

    @discord.ui.button(label='Ver lista', custom_id='list')
    async def roster(self, interaction, button):
        event = await self.bot.store.snapshot(self.war)
        view = RosterView(interaction.user.id, event)
        await interaction.response.send_message(embed=view.page(), view=view, ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())


class RosterView(PrivateView):
    def __init__(self, owner, event):
        super().__init__(owner)
        self.event, self.index = event, 0
        self.pages = []
        labels = {'yes': 'Confirmado', 'waiting': 'En espera', 'no': 'No participa'}
        for role in (*ROLES, None):
            rows = [r for r in event['signups'] if r['role'] == role]
            for start in range(0, len(rows), 20):
                lines = [f"<@{r['user']}> · {clean(r['class'] or r['main'] or 'sin clase')} · {labels[r['status']]}"
                         for r in rows[start:start + 20]]
                self.pages.append((role or 'NO PARTICIPAN', '\n'.join(lines)))
        if not self.pages:
            self.pages = [('Participantes', 'Todavía no hay respuestas.')]

    def page(self):
        role, text = self.pages[self.index]
        embed = discord.Embed(title=f"Guerra #{self.event['id']} · {role}", description=text)
        embed.set_footer(text=f'Página {self.index + 1}/{len(self.pages)}')
        self.previous.disabled = self.index == 0
        self.next_page.disabled = self.index == len(self.pages) - 1
        return embed

    @discord.ui.button(label='Anterior')
    async def previous(self, interaction, button):
        self.index = max(0, self.index - 1)
        await interaction.response.edit_message(embed=self.page(), view=self, allowed_mentions=discord.AllowedMentions.none())

    @discord.ui.button(label='Siguiente')
    async def next_page(self, interaction, button):
        self.index = min(len(self.pages) - 1, self.index + 1)
        await interaction.response.edit_message(embed=self.page(), view=self, allowed_mentions=discord.AllowedMentions.none())


class ServerSelect(discord.ui.Select):
    def __init__(self):
        super().__init__(placeholder='¿En qué servidor será la Node War?',
                         options=[discord.SelectOption(label=f'{s} · {t}', value=s) for s, t in SERVERS.items()])

    async def callback(self, interaction):
        await interaction.response.send_modal(TotalModal(self.view.bot, self.values[0]))


class CreateView(PrivateView):
    def __init__(self, bot, owner):
        super().__init__(owner, admin=True)
        self.bot = bot
        self.add_item(ServerSelect())


class TotalModal(SafeModal, title='Jugadores requeridos'):
    total = discord.ui.TextInput(label='¿Cuántos jugadores necesitas?', placeholder='Ejemplo: 30', max_length=3)
    deadline = discord.ui.TextInput(label='Cierre: DD/MM/AAAA HH:MM (Chile)', placeholder='Vacío = sin cierre automático', required=False, max_length=16)

    def __init__(self, bot, server):
        super().__init__()
        self.bot, self.server = bot, server

    async def on_submit(self, interaction):
        if not is_admin(interaction):
            raise ValueError('Solo administradores pueden crear guerras.')
        try:
            total = int(self.total.value)
        except ValueError:
            raise ValueError('Introduce un número entero.') from None
        if not 1 <= total <= 200:
            raise ValueError('Introduce entre 1 y 200 jugadores.')
        closes_at = parse_deadline(self.deadline.value)
        view = CapacityView(self.bot, interaction.user.id, self.server, total, closes_at)
        await interaction.response.send_message(f'{self.server} · {SERVERS[self.server]} · {total} jugadores. Ahora configura los cupos por rol.', view=view, ephemeral=True)


class CapacityView(PrivateView):
    def __init__(self, bot, owner, server, total, closes_at=None):
        super().__init__(owner, admin=True)
        self.bot, self.server, self.total = bot, server, total
        self.closes_at = closes_at

    @discord.ui.button(label='Configurar cupos por rol', style=discord.ButtonStyle.primary)
    async def configure(self, interaction, button):
        await interaction.response.send_modal(CapacityModal(self.bot, self.server, self.total, self.closes_at))


class CapacityModal(SafeModal, title='Cupos por rol'):
    def __init__(self, bot, server, total, closes_at=None):
        super().__init__()
        self.bot, self.server, self.total = bot, server, total
        self.closes_at = closes_at
        for role in ROLES:
            self.add_item(discord.ui.TextInput(label=role, placeholder='0 para no asignar cupos', max_length=3))

    async def on_submit(self, interaction):
        if not is_admin(interaction):
            raise ValueError('Solo administradores pueden crear guerras.')
        try:
            caps = {r: int(item.value) for r, item in zip(ROLES, self.children)}
        except ValueError:
            raise ValueError('Todos los cupos deben ser números enteros.') from None
        validate(self.server, self.total, caps)
        view = PublishView(self.bot, interaction.user.id, self.server, self.total, caps, self.closes_at)
        preview = {'id': 'borrador', 'server': self.server, 'required': self.total, 'caps': caps, 'closed': False, 'signups': [], 'closes_at': self.closes_at}
        await interaction.response.send_message('Revisa el anuncio. Se publicará en el canal configurado con /m setup; si aún no hay configuración, se usará este canal.', embed=announcement(preview), view=view, ephemeral=True)


class PublishView(PrivateView):
    def __init__(self, bot, owner, server, total, caps, closes_at=None):
        super().__init__(owner, admin=True)
        self.bot, self.server, self.total, self.caps = bot, server, total, caps
        self.closes_at = closes_at
        self.published = False
        self.lock = asyncio.Lock()

    @discord.ui.button(label='Publicar anuncio', style=discord.ButtonStyle.success)
    async def publish(self, interaction, button):
        await interaction.response.defer(ephemeral=True)
        async with self.lock:
            if self.published:
                await feedback(interaction, 'Este anuncio ya fue publicado.')
                return
            config = await self.bot.store.settings(interaction.guild_id)
            channel = announcement_channel(interaction.guild, config['channel']) if config else interaction.channel
            war = await self.bot.store.create(interaction.guild_id, channel.id, self.server, self.total, self.caps, self.closes_at)
            event = await self.bot.store.snapshot(war)
            try:
                message = await channel.send(embed=announcement(event), view=WarView(self.bot, war), allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                await self.bot.store.close(war, interaction.guild_id)
                raise
            self.published = True
            await self.bot.store.bind(war, message.id)
            await interaction.edit_original_response(content=f'Anuncio publicado: {message.jump_url}', embed=None, view=None)
            self.stop()

    @discord.ui.button(label='Cancelar', style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction, button):
        async with self.lock:
            self.published = True
            await interaction.response.edit_message(content='Borrador cancelado.', embed=None, view=None)
            self.stop()


class EditWarView(PrivateView):
    def __init__(self, bot, owner, war):
        super().__init__(owner, admin=True)
        self.bot, self.war = bot, war

    async def event(self, interaction):
        require_admin(interaction)
        event = await self.bot.store.snapshot(self.war)
        if event['guild'] != interaction.guild_id or not event['message']:
            raise ValueError('El anuncio no pertenece a este servidor o no está publicado.')
        return event

    @discord.ui.button(label='Cambiar hora de cierre', style=discord.ButtonStyle.primary)
    async def deadline(self, interaction, button):
        await interaction.response.send_modal(EditDeadlineModal(self.bot, await self.event(interaction)))

    @discord.ui.button(label='Cambiar cupos por rol', style=discord.ButtonStyle.primary)
    async def capacities(self, interaction, button):
        await interaction.response.send_modal(EditCapsModal(self.bot, await self.event(interaction)))


async def apply_edit(bot, interaction, war, **changes):
    require_admin(interaction)
    await interaction.response.defer(ephemeral=True)
    async with bot.war_locks[war]:
        await bot.store.edit(war, interaction.guild_id, **changes)
        updated = await bot.refresh(war)
        event = await bot.store.snapshot(war)
    message = ('Anuncio actualizado.' if updated else
               'Cambios guardados. Discord no permitió actualizar el anuncio; se reintentará automáticamente.')
    if is_closed(event):
        message += ' Las inscripciones siguen cerradas.'
    else:
        message += ' Las inscripciones están abiertas.'
    await interaction.followup.send(message, embed=announcement(event), ephemeral=True,
                                    allowed_mentions=discord.AllowedMentions.none())


class EditDeadlineModal(SafeModal, title='Editar cierre de inscripciones'):
    deadline = discord.ui.TextInput(label='Cierre: DD/MM/AAAA HH:MM (Chile)',
                                    placeholder='Vacío = sin cierre automático', required=False, max_length=16)
    reopen = discord.ui.TextInput(label='Reabrir si está cerrada (sí/no)', default='no', max_length=3)

    def __init__(self, bot, event):
        super().__init__()
        self.bot, self.war = bot, event['id']
        if event.get('closes_at') is not None:
            self.deadline.default = datetime.fromtimestamp(event['closes_at'], ZoneInfo('America/Santiago')).strftime('%d/%m/%Y %H:%M')

    async def on_submit(self, interaction):
        require_admin(interaction)
        value = self.reopen.value.strip().lower()
        if value not in ('sí', 'si', 'no'):
            raise ValueError('En Reabrir escribe sí o no.')
        await apply_edit(self.bot, interaction, self.war,
                         closes_at=parse_deadline(self.deadline.value), reopen=value in ('sí', 'si'))


class EditCapsModal(SafeModal, title='Editar cupos por rol'):
    def __init__(self, bot, event):
        super().__init__()
        self.bot, self.war = bot, event['id']
        for role in ROLES:
            self.add_item(discord.ui.TextInput(label=role, default=str(event['caps'][role]), max_length=3))

    async def on_submit(self, interaction):
        require_admin(interaction)
        try:
            caps = {role: int(item.value) for role, item in zip(ROLES, self.children)}
        except ValueError:
            raise ValueError('Todos los cupos deben ser números enteros.') from None
        await apply_edit(self.bot, interaction, self.war, caps=caps)


class Machiavelli(commands.Bot):
    def __init__(self, database):
        super().__init__(
            command_prefix=commands.when_mentioned, intents=discord.Intents.default(),
            allowed_mentions=discord.AllowedMentions.none(),
            allowed_contexts=app_commands.AppCommandContext(guild=True, dm_channel=False, private_channel=False),
            allowed_installs=app_commands.AppInstallationType(guild=True, user=False))
        self.store = Store(database)
        self.war_locks = defaultdict(asyncio.Lock)
        self.dirty = set()

    async def setup_hook(self):
        await self.store.init()
        await self.store.close_due()
        for event in await self.store.wars(include_closed=True):
            self.add_view(WarView(self, event['id'], is_closed(event)), message_id=event['message'])
            self.dirty.add(event['id'])
        await self.tree.sync()
        guild_id = os.getenv('DISCORD_GUILD_ID')
        if guild_id:
            guild = discord.Object(id=int(guild_id))
            # Retirar los comandos de prueba anteriores para evitar duplicados
            # con los comandos globales disponibles en todos los servidores.
            self.tree.clear_commands(guild=guild)
            await self.tree.sync(guild=guild)
        self.retry_updates.start()

    async def can_call(self, interaction):
        config = await self.store.settings(interaction.guild_id)
        return is_caller(interaction.user, config['caller_role'] if config else None)

    async def close(self):
        self.retry_updates.cancel()
        await super().close()

    async def refresh(self, war):
        event = await self.store.snapshot(war)
        if not event['message']:
            return False
        try:
            channel = self.get_channel(event['channel']) or await self.fetch_channel(event['channel'])
            await channel.get_partial_message(event['message']).edit(embed=announcement(event), view=WarView(self, war, is_closed(event)), allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            log.warning('No se pudo actualizar la guerra %s; se reintentará.', war)
            self.dirty.add(war)
            return False
        self.dirty.discard(war)
        return True

    @tasks.loop(seconds=10)
    async def retry_updates(self):
        self.dirty.update(await self.store.close_due())
        for war in list(self.dirty):
            async with self.war_locks[war]:
                await self.refresh(war)

    @retry_updates.before_loop
    async def before_retry(self):
        await self.wait_until_ready()


def build_bot(database='data/machiavelli.db'):
    bot = Machiavelli(database)

    @bot.tree.command(name='registro', description='Registra o actualiza tu nombre de Familia y clase main')
    @app_commands.guild_only()
    async def register(interaction: discord.Interaction):
        await interaction.response.send_modal(RegisterModal(bot, await bot.store.profile(interaction.guild_id, interaction.user.id)))

    management = app_commands.Group(name='m', description='Configura Machiavelli para este servidor',
                                    guild_only=True, default_permissions=discord.Permissions(administrator=True))

    @management.command(name='setup', description='Configura el canal de Node Wars y el rol autorizado como CALLER')
    @app_commands.check(require_admin)
    async def setup(interaction: discord.Interaction):
        config = await bot.store.settings(interaction.guild_id)
        view = SetupView(bot, interaction.user.id, config)
        await interaction.response.send_message(view.summary(), view=view, ephemeral=True)

    bot.tree.add_command(management)

    group = app_commands.Group(name='nw' , description='Organiza las Node Wars', guild_only=True, default_permissions=discord.Permissions(administrator=True))

    @group.command(name='crear', description='Asistente para preparar un anuncio de Node War')
    @app_commands.check(require_admin)
    async def create(interaction: discord.Interaction):
        await interaction.response.send_message('Primero, selecciona el servidor. El tier se asigna automáticamente.', view=CreateView(bot, interaction.user.id), ephemeral=True)

    @group.command(name='editar', description='Cambia el cierre y los cupos de un anuncio publicado')
    @app_commands.describe(numero='Número de guerra que aparece al pie del anuncio')
    @app_commands.check(require_admin)
    async def edit(interaction: discord.Interaction, numero: int):
        event = await bot.store.snapshot(numero)
        if event['guild'] != interaction.guild_id or not event['message']:
            raise ValueError('El anuncio no pertenece a este servidor o no está publicado.')
        await interaction.response.send_message(
            'Elige qué cambiar. Los formularios muestran los valores actuales. '
            'El total requerido será la suma de los cupos. Al reducir cupos, los últimos inscritos pasan a espera; '
            'al aumentarlos, entran los primeros de la cola. Cambiar el cierre no reabre una guerra cerrada '
            'salvo que indiques «sí» en Reabrir.',
            embed=announcement(event), view=EditWarView(bot, interaction.user.id, numero), ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none())

    @group.command(name='cerrar', description='Cierra las inscripciones de una guerra')
    @app_commands.check(require_admin)
    async def close(interaction: discord.Interaction, numero: int):
        event = await bot.store.snapshot(numero)
        if event['guild'] != interaction.guild_id:
            raise ValueError('Esta guerra no pertenece a este servidor de Discord.')
        await interaction.response.defer(ephemeral=True)
        async with bot.war_locks[numero]:
            await bot.store.close(numero, interaction.guild_id)
            updated = await bot.refresh(numero)
        await feedback(interaction, 'Inscripciones cerradas.' + ('' if updated else ' Actualización del anuncio pendiente.'))

    bot.tree.add_command(group)

    @bot.listen('on_interaction')
    async def trace_admin_interaction(interaction):
        if interaction.type == discord.InteractionType.application_command and interaction.data.get('name') in ('m', 'nw'):
            log.warning('Comando administrativo recibido: comando=%s servidor=%s administrador=%s',
                        interaction.data['name'], interaction.guild_id, interaction.permissions.administrator)

    @bot.tree.error
    async def error(interaction, error):
        cause = getattr(error, 'original', error)
        if isinstance(cause, app_commands.MissingPermissions):
            await feedback(interaction, 'Este comando es solo para administradores.')
        elif isinstance(cause, ValueError):
            await feedback(interaction, str(cause))
        else:
            log.exception('Error en comando', exc_info=error)
            await feedback(interaction, 'No se pudo completar el comando. Inténtalo de nuevo.')

    return bot


def main():
    load_dotenv()
    token = os.getenv('DISCORD_TOKEN')
    if not token:
        raise SystemExit('Falta DISCORD_TOKEN en el archivo .env local. No lo compartas ni lo subas a GitHub.')
    build_bot(os.getenv('DATABASE_PATH', 'data/machiavelli.db')).run(token)
