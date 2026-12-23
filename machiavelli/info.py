"""Panel informativo y asistentes administrativos independientes de las inscripciones."""
import asyncio
import logging
import time
from collections import defaultdict
from datetime import datetime

import discord
from discord import app_commands

from .bot import SafeModal, PrivateView, require_admin, clean, feedback
from .info_domain import DAYS, ZONE, parse_hour, parse_session, next_weekly, validate_section

log = logging.getLogger(__name__)


def short(text, limit=80):
    text = clean(text)
    return text if len(text) <= limit else text[:limit-1] + '…'


def add_lines(embed, title, lines, empty):
    result = []
    for index, line in enumerate(lines):
        if len('\n'.join([*result, line])) > 780:
            result.append(f'… y {len(lines)-index} más. Consulta el comando de configuración.')
            break
        result.append(line)
    embed.add_field(name=title, value='\n'.join(result) or empty, inline=False)


async def info_embed(bot, guild_id, now=None):
    now = time.time() if now is None else now
    sections = {name: (await bot.store.info_section(guild_id, name))['data']
                for name in ('intro', 'schedule', 'bosses', 'conflicts')}
    alliance = (await bot.store.alliance(guild_id))['names']
    guild = bot.get_guild(guild_id)
    name = alliance[0] if alliance else (guild.name if guild else 'Gremio')
    intro = sections['intro'] or '¡Bienvenido al gremio! Aquí encontrarás nuestras alianzas y actividades programadas.'
    embed = discord.Embed(title=f'Información · {short(name, 150)}', description=short(intro, 1000), color=discord.Color.gold())
    add_lines(embed, 'Alianzas', [f'• {short(n)}' + (' (nuestro gremio)' if i == 0 else '') for i, n in enumerate(alliance)], 'Sin alianza configurada.')
    active = [r for r in sections['conflicts'] or [] if r['ends_at'] > now]
    add_lines(embed, 'Guerras entre gremios',
              [f"• {short(r['name'])} — termina <t:{r['ends_at']}:f> (<t:{r['ends_at']}:R>)" for r in active],
              'Sin guerras activas registradas.')
    schedule = sections['schedule']
    weekly = []
    if schedule:
        for day in schedule['days']:
            stamp = next_weekly(day, schedule['hour'], now)
            kind = 'Asedio' if day == 5 else 'Node War'
            weekly.append((stamp, f"• {DAYS[day]} · {kind} · {schedule['hour']} — <t:{stamp}:f>"))
    add_lines(embed, 'Próximas jornadas habituales', [line for _, line in sorted(weekly)], 'Horario semanal sin configurar.')
    events = [r for r in await bot.store.wars(include_closed=True)
              if r['guild'] == guild_id and not r['finished'] and r['starts_at'] is not None and r['starts_at'] > now]
    events.sort(key=lambda r: r['starts_at'])
    add_lines(embed, 'Guerras anunciadas',
              [f"• [{'Asedio' if r.get('kind') == 'siege' else 'Node War'} #{r['round']} · {r['server']}](https://discord.com/channels/{guild_id}/{r['channel']}/{r['message']}) — <t:{r['starts_at']}:f>" for r in events],
              'Sin anuncios futuros preparados.')
    bosses = sections['bosses']
    lines = []
    if bosses:
        for session in bosses['sessions']:
            stamp = next_weekly(session['day'], session['hour'], now)
            rounds = '2 rondas seguidas' if len(bosses['sessions']) == 1 else '1 ronda'
            lines.append(f"• {DAYS[session['day']]} {session['hour']} · {rounds} — <t:{stamp}:f>")
        lines.append('**Orden de cada ronda:**')
        lines.extend(f'{i+1}. {short(name, 40)}' for i, name in enumerate(bosses['order']))
        lines.append('Todos seguidos; cada boss se hace dos veces por semana.')
    add_lines(embed, 'Bosses de gremio', lines, 'Bosses sin configurar.')
    embed.set_footer(text='Horarios semanales: Chile continental · Las fechas de Discord se muestran en tu hora local.')
    return embed


class InfoService:
    def __init__(self, bot):
        self.bot = bot
        self.locks = defaultdict(asyncio.Lock)
        self.cached = {}
        self.missing = set()

    async def panel(self, guild):
        return next((p for p in await self.bot.store.info_panels() if p['guild'] == guild), None)

    async def refresh(self, guild):
        async with self.locks[guild]:
            panel = await self.panel(guild)
            if not panel:
                return True
            if guild in self.missing:
                return False
            embed = await info_embed(self.bot, guild)
            payload = embed.to_dict()
            if self.cached.get(guild) == payload:
                return True
            try:
                channel = self.bot.get_channel(panel['channel']) or await self.bot.fetch_channel(panel['channel'])
                await channel.get_partial_message(panel['message']).edit(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            except discord.NotFound:
                self.missing.add(guild)
                log.warning('Panel de información eliminado en servidor %s. Se puede recrear con /info.', guild)
                return False
            except discord.HTTPException:
                log.warning('Actualización del panel de información pendiente en servidor %s.', guild)
                return False
            self.cached[guild] = payload
            return True

    async def refresh_all(self):
        for panel in await self.bot.store.info_panels():
            await self.refresh(panel['guild'])

    async def publish(self, interaction):
        guild = interaction.guild_id
        async with self.locks[guild]:
            panel = await self.panel(guild)
            embed = await info_embed(self.bot, guild)
            if panel:
                try:
                    channel = self.bot.get_channel(panel['channel']) or await self.bot.fetch_channel(panel['channel'])
                    await channel.get_partial_message(panel['message']).edit(embed=embed, allowed_mentions=discord.AllowedMentions.none())
                    self.cached[guild] = embed.to_dict()
                    self.missing.discard(guild)
                    return f"Panel actualizado en <#{panel['channel']}>."
                except discord.NotFound:
                    pass
            channel = interaction.channel
            if not isinstance(channel, discord.TextChannel):
                raise ValueError('Ejecuta /info en un canal de texto del servidor.')
            permissions = channel.permissions_for(interaction.guild.me)
            if not all(getattr(permissions, p) for p in ('view_channel', 'send_messages', 'embed_links')):
                raise ValueError('Necesito Ver canal, Enviar mensajes e Insertar enlaces en este canal.')
            message = await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            await self.bot.store.bind_info(guild, channel.id, message.id)
            self.cached[guild] = embed.to_dict()
            self.missing.discard(guild)
            return f'Panel publicado: {message.jump_url}'


async def saved(bot, interaction, section, data, revision):
    require_admin(interaction)
    await interaction.response.defer(ephemeral=True)
    await bot.store.save_info_section(interaction.guild_id, section, data, revision)
    updated = await bot.info_service.refresh(interaction.guild_id)
    text = 'Configuración guardada.'
    panel = await bot.info_service.panel(interaction.guild_id)
    if not panel:
        text += ' Usa /info en el canal elegido para publicar el panel.'
    elif not updated:
        text += ' El panel no pudo actualizarse; se reintentará. Si fue eliminado, recréalo con /info.'
    else:
        text += ' Panel de información actualizado.'
    await interaction.followup.send(text, ephemeral=True)


class IntroModal(SafeModal, title='Introducción del gremio'):
    intro = discord.ui.TextInput(label='Breve introducción', style=discord.TextStyle.paragraph, max_length=700)

    def __init__(self, bot, current):
        super().__init__()
        self.bot, self.current = bot, current
        self.intro.default = current['data'] or '¡Bienvenido al gremio! Aquí encontrarás nuestras alianzas y actividades programadas.'

    async def on_submit(self, interaction):
        await saved(self.bot, interaction, 'intro', self.intro.value.strip(), self.current['revision'])


class InfoView(PrivateView):
    def __init__(self, bot, owner):
        super().__init__(owner, admin=True)
        self.bot = bot

    @discord.ui.button(label='Editar introducción')
    async def intro(self, interaction, button):
        require_admin(interaction)
        current = await self.bot.store.info_section(interaction.guild_id, 'intro')
        await interaction.response.send_modal(IntroModal(self.bot, current))

    @discord.ui.button(label='Publicar / actualizar panel', style=discord.ButtonStyle.success)
    async def publish(self, interaction, button):
        require_admin(interaction)
        await interaction.response.defer(ephemeral=True)
        text = await self.bot.info_service.publish(interaction)
        await interaction.followup.send(text, ephemeral=True)


class ScheduleDays(discord.ui.Select):
    def __init__(self, current):
        data = current['data'] or {}
        super().__init__(placeholder='Días de Node War / asedio', min_values=1, max_values=7,
            options=[discord.SelectOption(label=day + (' (Asedio)' if i == 5 else ''), value=str(i),
                                          default=i in data.get('days', [])) for i, day in enumerate(DAYS)])

    async def callback(self, interaction):
        require_admin(interaction)
        self.view.days = sorted(map(int, self.values))
        await interaction.response.edit_message(content='Días: ' + ', '.join(DAYS[d] for d in self.view.days) + '. Ahora indica la hora común.', view=self.view)


class ScheduleModal(SafeModal, title='Hora común de Node War y asedio'):
    hour = discord.ui.TextInput(label='Hora de Chile (HH:MM)', placeholder='21:00', max_length=5)

    def __init__(self, bot, current, days):
        super().__init__()
        self.bot, self.current, self.days = bot, current, list(days)
        if current['data']:
            self.hour.default = current['data']['hour']

    async def on_submit(self, interaction):
        await saved(self.bot, interaction, 'schedule', {'days': self.days, 'hour': parse_hour(self.hour.value)}, self.current['revision'])


class ClearConfigView(PrivateView):
    def __init__(self, bot, owner, section, revision, data):
        super().__init__(owner, admin=True)
        self.bot, self.section, self.revision, self.data = bot, section, revision, data

    @discord.ui.button(label='Confirmar eliminación', style=discord.ButtonStyle.danger)
    async def confirm(self, interaction, button):
        await saved(self.bot, interaction, self.section, self.data, self.revision)
        self.stop()

    @discord.ui.button(label='Cancelar')
    async def cancel(self, interaction, button):
        await interaction.response.edit_message(content='Cancelado. Se conserva la configuración.', view=None)
        self.stop()


async def ask_clear(bot, interaction, section, current, data=None):
    require_admin(interaction)
    await interaction.response.send_message('¿Eliminar esta configuración del panel?',
        view=ClearConfigView(bot, interaction.user.id, section, current['revision'], data), ephemeral=True)


class ScheduleView(PrivateView):
    def __init__(self, bot, owner, current):
        super().__init__(owner, admin=True)
        self.bot, self.current = bot, current
        self.days = list((current['data'] or {}).get('days', []))
        self.add_item(ScheduleDays(current))

    @discord.ui.button(label='Configurar hora común', row=1, style=discord.ButtonStyle.primary)
    async def hour(self, interaction, button):
        require_admin(interaction)
        if not self.days:
            raise ValueError('Selecciona primero los días de juego.')
        await interaction.response.send_modal(ScheduleModal(self.bot, self.current, self.days))

    @discord.ui.button(label='Quitar horario', row=1)
    async def clear(self, interaction, button):
        await ask_clear(self.bot, interaction, 'schedule', self.current)


class BossModal(SafeModal, title='Bosses de gremio · dos rondas semanales'):
    first = discord.ui.TextInput(label='Primera jornada: día HH:MM (Chile)', placeholder='viernes 21:00', max_length=20)
    second = discord.ui.TextInput(label='Segunda jornada (vacío = ambas el mismo día)', placeholder='domingo 20:00', required=False, max_length=20)
    order = discord.ui.TextInput(label='Orden de bosses: un nombre por línea', style=discord.TextStyle.paragraph, max_length=650)

    def __init__(self, bot, current):
        super().__init__()
        self.bot, self.current = bot, current
        if current['data']:
            data = current['data']
            self.first.default = self.session_text(data['sessions'][0])
            if len(data['sessions']) == 2:
                self.second.default = self.session_text(data['sessions'][1])
            self.order.default = '\n'.join(data['order'])

    @staticmethod
    def session_text(session):
        return f"{DAYS[session['day']]} {session['hour']}"

    async def on_submit(self, interaction):
        sessions = [parse_session(self.first.value)]
        if self.second.value.strip():
            sessions.append(parse_session(self.second.value))
        data = {'sessions': sessions, 'order': [s.strip() for s in self.order.value.splitlines() if s.strip()]}
        await saved(self.bot, interaction, 'bosses', data, self.current['revision'])


class BossView(PrivateView):
    def __init__(self, bot, owner, current):
        super().__init__(owner, admin=True)
        self.bot, self.current = bot, current

    @discord.ui.button(label='Configurar bosses', style=discord.ButtonStyle.primary)
    async def configure(self, interaction, button):
        require_admin(interaction)
        await interaction.response.send_modal(BossModal(self.bot, self.current))

    @discord.ui.button(label='Quitar programación')
    async def clear(self, interaction, button):
        await ask_clear(self.bot, interaction, 'bosses', self.current)


class ConflictCountModal(SafeModal, title='Guerras entre gremios'):
    count = discord.ui.TextInput(label='¿Con cuántos gremios? (0 = ninguna)', placeholder='0 a 20', max_length=2)

    def __init__(self, bot, current):
        super().__init__()
        self.bot, self.current = bot, current
        self.count.default = str(len([r for r in current['data'] or [] if r['ends_at'] > time.time()]))

    async def on_submit(self, interaction):
        require_admin(interaction)
        try:
            count = int(self.count.value)
        except ValueError:
            raise ValueError('Introduce un número entre 0 y 20.') from None
        if not 0 <= count <= 20:
            raise ValueError('Introduce un número entre 0 y 20.')
        if count == 0:
            await ask_clear(self.bot, interaction, 'conflicts', self.current, [])
            return
        view = ConflictNamesView(self.bot, interaction.user.id, self.current, count)
        await interaction.response.send_message(
            'Indica cada gremio y cuánto tiempo queda. Formato: Nombre | horas restantes (ejemplo: Rival | 48). '
            'Puedes usar decimales, por ejemplo 1.5. Esta lista reemplazará las guerras registradas al confirmar.', view=view, ephemeral=True)


class ConflictNamesView(PrivateView):
    def __init__(self, bot, owner, current, count, entries=None):
        super().__init__(owner, admin=True)
        self.bot, self.current, self.count, self.entries = bot, current, count, list(entries or [])

    @discord.ui.button(label='Ingresar gremios y duración', style=discord.ButtonStyle.primary)
    async def enter(self, interaction, button):
        require_admin(interaction)
        await interaction.response.send_modal(ConflictNamesModal(self))


class ConflictNamesModal(SafeModal, title='Gremios y tiempo restante'):
    def __init__(self, wizard):
        super().__init__()
        self.wizard = wizard
        existing = [r for r in wizard.current['data'] or [] if r['ends_at'] > time.time()]
        for i in range(len(wizard.entries), min(len(wizard.entries)+5, wizard.count)):
            default = None
            if i < len(existing):
                hours = max(0.01, (existing[i]['ends_at']-time.time())/3600)
                default = f"{existing[i]['name']} | {hours:.2f}"
            self.add_item(discord.ui.TextInput(label=f'Gremio {i+1}: nombre | horas restantes', placeholder='Rival | 48', default=default, max_length=90))

    async def on_submit(self, interaction):
        require_admin(interaction)
        entries = list(self.wizard.entries)
        for field in self.children:
            try:
                name, hours = field.value.rsplit('|', 1)
                duration = float(hours.strip().replace(',', '.'))
                if not 0 < duration <= 8760:
                    raise ValueError()
            except ValueError:
                raise ValueError('Usa Nombre | horas restantes, entre más de 0 y 8760 horas.') from None
            entries.append({'name': name.strip(), 'ends_at': int(time.time()+duration*3600)})
        validate_section('conflicts', entries)
        wizard = self.wizard
        if len(entries) < wizard.count:
            view = ConflictNamesView(wizard.bot, interaction.user.id, wizard.current, wizard.count, entries)
            message = f'Llevas {len(entries)}/{wizard.count} gremios. Continúa con los siguientes.'
        else:
            view = ConflictConfirmView(wizard.bot, interaction.user.id, wizard.current, entries)
            message = '**Revisa las guerras:**\n' + '\n'.join(f"• {short(r['name'], 64)} — hasta <t:{r['ends_at']}:f>" for r in entries)
        await interaction.response.send_message(embed=discord.Embed(description=message), view=view, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


class ConflictConfirmView(PrivateView):
    def __init__(self, bot, owner, current, entries):
        super().__init__(owner, admin=True)
        self.bot, self.current, self.entries = bot, current, entries

    @discord.ui.button(label='Guardar guerras', style=discord.ButtonStyle.success)
    async def confirm(self, interaction, button):
        await saved(self.bot, interaction, 'conflicts', self.entries, self.current['revision'])
        self.stop()

    @discord.ui.button(label='Cancelar')
    async def cancel(self, interaction, button):
        await interaction.response.edit_message(content='Cancelado. Las guerras anteriores se mantienen.', view=None)
        self.stop()


def register_info_commands(bot):
    @bot.tree.command(name='info', description='Publica o actualiza el panel informativo del gremio')
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.check(require_admin)
    async def info(interaction: discord.Interaction):
        panel = await bot.info_service.panel(interaction.guild_id)
        text = (f"El panel se actualizará en <#{panel['channel']}>. Si fue eliminado, se recreará en este canal." if panel else
                'El panel se publicará en este canal. Puedes editar la introducción antes de publicarlo.')
        await interaction.response.send_message(text, embed=await info_embed(bot, interaction.guild_id),
            view=InfoView(bot, interaction.user.id), ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @bot.tree.command(name='horarios', description='Configura los días y la hora común de Node Wars y asedios')
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.check(require_admin)
    async def schedule(interaction: discord.Interaction):
        current = await bot.store.info_section(interaction.guild_id, 'schedule')
        await interaction.response.send_message(
            'Selecciona los días habituales; el sábado corresponde a asedio. Todos usarán la misma hora de Chile. '
            'Este calendario es informativo: los anuncios de guerras conservan su fecha y hora propias.',
            view=ScheduleView(bot, interaction.user.id, current), ephemeral=True)

    @bot.tree.command(name='boss', description='Configura dos rondas semanales de bosses y su orden')
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.check(require_admin)
    async def boss(interaction: discord.Interaction):
        current = await bot.store.info_section(interaction.guild_id, 'bosses')
        await interaction.response.send_message(
            'Configura una jornada con dos rondas seguidas o dos días distintos con una ronda por día. '
            'Cada ronda recorre todos los bosses en el orden indicado.',
            view=BossView(bot, interaction.user.id, current), ephemeral=True)

    @bot.tree.command(name='guerra', description='Registra los gremios enemigos y el tiempo restante de cada guerra')
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.check(require_admin)
    async def conflicts(interaction: discord.Interaction):
        current = await bot.store.info_section(interaction.guild_id, 'conflicts')
        await interaction.response.send_modal(ConflictCountModal(bot, current))
