"""Ausencias informativas por miembro y servidor, sin alterar inscripciones."""
import math
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import discord
from discord import app_commands

from .bot import SafeModal, PrivateView, require_admin

ZONE = ZoneInfo('America/Santiago')


def duration_text(days):
    weeks, remainder = divmod(days, 7)
    parts = []
    if weeks:
        parts.append(f'{weeks} ' + ('semana' if weeks == 1 else 'semanas'))
    if remainder or not parts:
        parts.append(f'{remainder} ' + ('día' if remainder == 1 else 'días'))
    return ' y '.join(parts)


def absence_end(now, days):
    # Días de calendario en Chile; conservar la hora local tras cambios de horario.
    local = datetime.fromtimestamp(now, ZONE)
    target = local.replace(tzinfo=None) + timedelta(days=days)
    # En el salto de primavera, llevar una hora inexistente a la siguiente válida.
    return int(target.replace(tzinfo=ZONE, fold=0).timestamp())


def remaining_days(ends_at, now):
    end_local = datetime.fromtimestamp(ends_at, ZONE).replace(tzinfo=None)
    now_local = datetime.fromtimestamp(now, ZONE).replace(tzinfo=None)
    return max(0, math.ceil((end_local-now_local).total_seconds()/86400))


class AbsenceStore:
    def __init__(self, store):
        self.store = store

    async def get(self, guild, user):
        async with self.store.transaction() as db:
            row = await (await db.execute('SELECT * FROM absences WHERE guild=? AND user=?', (guild,user))).fetchone()
            return dict(row) if row else None

    async def set(self, guild, user, days, revision, now=None):
        if type(days) is not int or not 0 <= days <= 365:
            raise ValueError('Indica de 1 a 365 días, o 0 si ya regresaste.')
        now = int(time.time() if now is None else now)
        end = absence_end(now, days) if days else now
        async with self.store.transaction() as db:
            row = await (await db.execute('SELECT revision FROM absences WHERE guild=? AND user=?', (guild,user))).fetchone()
            if (row['revision'] if row else 0) != revision:
                raise ValueError('Tu ausencia cambió desde que abriste el formulario. Vuelve a usar /ausencia.')
            await db.execute('INSERT INTO absences VALUES (?,?,?,?,?,?) ON CONFLICT(guild,user) DO UPDATE SET starts_at=excluded.starts_at,ends_at=excluded.ends_at,days=excluded.days,revision=excluded.revision',
                             (guild,user,now,end,days,revision+1))
        return {'guild':guild,'user':user,'starts_at':now,'ends_at':end,'days':days,'revision':revision+1}

    async def active(self, guild, now=None):
        now = time.time() if now is None else now
        async with self.store.transaction() as db:
            rows = await (await db.execute('SELECT * FROM absences WHERE guild=? AND starts_at<=? AND ends_at>? AND days>0 ORDER BY ends_at,user',
                                          (guild,now,now))).fetchall()
            return [dict(row) for row in rows]


class AbsenceModal(SafeModal, title='¿Cuántos días estarás ausente?'):
    days = discord.ui.TextInput(label='Días desde ahora (0 = ya regresé)', placeholder='Ejemplo: 21 = 3 semanas', max_length=3)

    def __init__(self, bot, guild, owner, current):
        super().__init__()
        self.bot, self.guild, self.owner = bot, guild, owner
        self.revision = current['revision'] if current else 0
        if current and current['ends_at'] > time.time():
            self.days.default = str(remaining_days(current['ends_at'], time.time()))

    async def on_submit(self, interaction):
        if interaction.guild_id != self.guild or interaction.user.id != self.owner:
            raise ValueError('Este formulario solo permite gestionar tu propia ausencia en este servidor.')
        try:
            days = int(self.days.value)
        except ValueError:
            raise ValueError('Escribe un número entero de días, por ejemplo 21 para tres semanas.') from None
        await interaction.response.defer(ephemeral=True)
        event = await AbsenceStore(self.bot.store).set(self.guild, self.owner, days, self.revision)
        if not days:
            text = 'Ausencia cancelada. Ya no aparecerás en la lista de ausencias vigentes.'
        else:
            text = (f"Ausencia registrada por **{duration_text(days)}** ({days} días), desde ahora.\n"
                    f"Regreso previsto: <t:{event['ends_at']}:F> (<t:{event['ends_at']}:R>).\n"
                    'Los administradores podrán consultarla con **/ausencias**. '
                    'Para actualizarla, usa /ausencia otra vez; escribe 0 si regresas antes.\n'
                    'Este aviso no cancela las inscripciones que ya tengas en guerras.')
        await interaction.followup.send(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


class AbsenceListView(PrivateView):
    PAGE_SIZE = 10

    def __init__(self, bot, owner, guild):
        super().__init__(owner, admin=True)
        self.bot, self.guild, self.index = bot, guild, 0

    async def page(self):
        now = time.time()
        rows = await AbsenceStore(self.bot.store).active(self.guild, now)
        pages = max(1, math.ceil(len(rows)/self.PAGE_SIZE))
        self.index = min(self.index, pages-1)
        embed = discord.Embed(title=f'Ausencias vigentes · {len(rows)}', color=discord.Color.gold(),
            description='Avisos de integrantes que no estarán disponibles temporalmente.' if rows else 'No hay ausencias vigentes registradas.')
        for row in rows[self.index*self.PAGE_SIZE:(self.index+1)*self.PAGE_SIZE]:
            remaining = remaining_days(row['ends_at'], now)
            embed.add_field(name=f"Ausencia de {duration_text(row['days'])}", inline=False,
                value=(f"<@{row['user']}>\nDesde <t:{row['starts_at']}:d> · Regreso <t:{row['ends_at']}:F>\n"
                       f"Tiempo restante: <t:{row['ends_at']}:R> (hasta {duration_text(remaining)})."))
        embed.set_footer(text=f'Página {self.index+1}/{pages} · Ausencias informativas, sin expulsiones automáticas')
        self.previous.disabled = self.index == 0
        self.next_page.disabled = self.index == pages-1
        return embed

    async def update(self, interaction):
        require_admin(interaction)
        if interaction.guild_id != self.guild:
            raise ValueError('Esta lista pertenece a otro servidor.')
        await interaction.response.edit_message(embed=await self.page(), view=self,
                                                allowed_mentions=discord.AllowedMentions.none())

    @discord.ui.button(label='Anterior')
    async def previous(self, interaction, button):
        self.index = max(0, self.index-1)
        await self.update(interaction)

    @discord.ui.button(label='Siguiente')
    async def next_page(self, interaction, button):
        self.index += 1
        await self.update(interaction)

    @discord.ui.button(label='Actualizar lista', style=discord.ButtonStyle.primary)
    async def refresh(self, interaction, button):
        await self.update(interaction)


def register_absence_commands(bot):
    @bot.tree.command(name='ausencia', description='Avisa cuántos días estarás ausente o cancela tu aviso al regresar')
    @app_commands.guild_only()
    async def absence(interaction: discord.Interaction):
        current = await AbsenceStore(bot.store).get(interaction.guild_id, interaction.user.id)
        await interaction.response.send_modal(AbsenceModal(bot, interaction.guild_id, interaction.user.id, current))

    @bot.tree.command(name='ausencias', description='Consulta las ausencias vigentes y cuándo regresa cada integrante')
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.check(require_admin)
    async def absences(interaction: discord.Interaction):
        view = AbsenceListView(bot, interaction.user.id, interaction.guild_id)
        await interaction.response.send_message(embed=await view.page(), view=view, ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())
