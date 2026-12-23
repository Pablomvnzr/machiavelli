"""Roles temporales y recordatorios persistentes de guerras publicadas."""
import asyncio
import json
import logging
import time
from collections import defaultdict
from datetime import datetime, timezone

import aiohttp
import discord
from discord import app_commands

from .bot import PrivateView, require_admin, is_admin, feedback
from .domain import war_end

log = logging.getLogger(__name__)
DANGEROUS_PERMISSIONS = ('administrator', 'manage_guild', 'manage_roles', 'manage_channels',
                         'manage_webhooks', 'kick_members', 'ban_members', 'moderate_members',
                         'manage_messages', 'mention_everyone', 'mute_members', 'deafen_members',
                         'move_members', 'manage_events', 'manage_threads', 'manage_nicknames',
                         'manage_expressions', 'manage_emojis_and_stickers', 'view_audit_log')


def validate_role(guild, role, caller_role=None):
    if role is None or role.is_default() or role.managed:
        raise ValueError('Elige un rol normal, exclusivo para participantes; no @everyone ni un rol de integración.')
    if role.id == caller_role or role.name == 'CALLER':
        raise ValueError('El rol temporal debe ser distinto del rol autorizado como CALLER.')
    if any(getattr(role.permissions, permission, False) for permission in DANGEROUS_PERMISSIONS):
        raise ValueError('Usa un rol de participación sin permisos de administración o moderación.')
    member = guild.me
    if member is None or not member.guild_permissions.manage_roles:
        raise ValueError('Machiavelli necesita el permiso Gestionar roles.')
    if role >= member.top_role:
        raise ValueError('Coloca el rol de Machiavelli por encima del rol temporal en la lista de roles del servidor.')
    return role


class ParticipationStore:
    def __init__(self, store):
        self.store = store

    async def configs(self):
        async with self.store.transaction() as db:
            return [dict(r) for r in await (await db.execute('SELECT * FROM participation_config')).fetchall()]

    async def config(self, guild):
        return next((c for c in await self.configs() if c['guild'] == guild), {'guild': guild, 'role': None, 'revision': 0})

    async def configure(self, guild, role, revision):
        async with self.store.transaction() as db:
            row = await (await db.execute('SELECT revision FROM participation_config WHERE guild=?', (guild,))).fetchone()
            if (row['revision'] if row else 0) != revision:
                raise ValueError('Otro administrador cambió el rol. Abre /rolnode otra vez.')
            await db.execute('INSERT INTO participation_config(guild,role,revision) VALUES (?,?,?) ON CONFLICT(guild) DO UPDATE SET role=excluded.role,revision=excluded.revision', (guild, role, revision+1))

    async def roles(self, guild=None):
        async with self.store.transaction() as db:
            query = 'SELECT * FROM participation_roles'
            args = ()
            if guild is not None:
                query += ' WHERE guild=?'
                args = (guild,)
            return [dict(r) for r in await (await db.execute(query,args)).fetchall()]

    async def record_role(self, guild, user, role, applied):
        async with self.store.transaction() as db:
            await db.execute('INSERT INTO participation_roles VALUES (?,?,?,?) ON CONFLICT(guild,user,role) DO UPDATE SET applied=excluded.applied', (guild,user,role,int(applied)))

    async def forget_role(self, guild, user, role):
        async with self.store.transaction() as db:
            await db.execute('DELETE FROM participation_roles WHERE guild=? AND user=? AND role=?', (guild,user,role))

    async def outboxes(self, event, phase, batches):
        async with self.store.transaction() as db:
            key=(event['id'],event['round'],event['starts_at'],phase)
            query='SELECT * FROM war_reminders WHERE war=? AND round=? AND starts_at=? AND phase=? ORDER BY batch'
            rows=await (await db.execute(query,key)).fetchall()
            if not rows:
                for index,(content,mentions) in enumerate(batches):
                    await db.execute('INSERT INTO war_reminders(war,round,starts_at,phase,batch,content,mentions) VALUES (?,?,?,?,?,?,?)',
                                     (*key,index,content,json.dumps(mentions)))
                rows=await (await db.execute(query,key)).fetchall()
            return [dict(row) for row in rows]

    async def delivery(self, row_id, state, message=None):
        async with self.store.transaction() as db:
            await db.execute('UPDATE war_reminders SET state=?,message=COALESCE(?,message),attempted_at=CASE WHEN ?=\'sending\' THEN COALESCE(attempted_at,?) ELSE attempted_at END WHERE id=?',
                             (state,message,state,int(time.time()),row_id))


def recipients(event):
    return {row['user'] for row in event['signups'] if row['status'] == 'yes'}


def active(event, now):
    end=war_end(event)
    return not event['finished'] and end is not None and now < end


def due_phases(event, now):
    if not active(event, now):
        return []
    start=event['starts_at']
    if start-900 <= now < start:
        return ['before']
    if start <= now < start+300:
        return ['start']
    return []


class ParticipationService:
    def __init__(self, bot):
        self.bot=bot
        self.db=ParticipationStore(bot.store)
        self.locks=defaultdict(asyncio.Lock)
        self.checked=set()
        self.last_errors={}

    async def events(self, guild):
        return [await self.bot.store.snapshot(row['id']) for row in await self.bot.store.wars(include_closed=True) if row['guild']==guild]

    async def sync_guild(self, guild_id):
        async with self.locks[guild_id]:
            return await self._sync(guild_id)

    async def _sync(self, guild_id):
        guild=self.bot.get_guild(guild_id)
        if guild is None:
            return False
        config=await self.db.config(guild_id)
        now=time.time()
        desired=set()
        role=guild.get_role(config['role']) if config['role'] else None
        okay=True
        if config['role']:
            try:
                settings=await self.bot.store.settings(guild_id)
                validate_role(guild,role,settings['caller_role'] if settings else None)
                desired=set().union(*(recipients(e) for e in await self.events(guild_id) if active(e,now)))
            except ValueError as error:
                self.last_errors[guild_id]=str(error)
                okay=False
        records={(r['user'],r['role']):r for r in await self.db.roles(guild_id)}
        # Las operaciones pendientes se registran antes de tocar Discord para
        # poder completar también una retirada tras un reinicio inesperado.
        targets={(user,config['role']) for user in desired}
        for user,role_id in sorted(set(records)|targets):
            wanted=(user,role_id) in targets
            record=records.get((user,role_id))
            key=(guild_id,user,role_id)
            if wanted and record and record['applied'] and key in self.checked:
                continue
            selected=guild.get_role(role_id)
            if selected is None:
                await self.db.forget_role(*key)
                self.checked.discard(key)
                continue
            try:
                member=await guild.fetch_member(user)
                has_role=any(r.id==role_id for r in member.roles)
                if wanted:
                    await self.db.record_role(*key,False)
                    if not has_role:
                        await member.add_roles(selected,reason='Inscripción confirmada en guerra de Machiavelli',atomic=True)
                    await self.db.record_role(*key,True)
                    self.checked.add(key)
                else:
                    if has_role:
                        await member.remove_roles(selected,reason='Fin o baja de participación en guerra de Machiavelli',atomic=True)
                    await self.db.forget_role(*key)
                    self.checked.discard(key)
            except discord.NotFound:
                await self.db.forget_role(*key)
                self.checked.discard(key)
            except (discord.HTTPException,aiohttp.ClientError,asyncio.TimeoutError):
                okay=False
                self.last_errors[guild_id]='No se pudo actualizar un rol. Revisa Gestionar roles y la jerarquía; se reintentará.'
                log.warning('Actualización de rol temporal pendiente en servidor %s.',guild_id)
        if okay:
            self.last_errors.pop(guild_id,None)
        return okay

    async def tick(self):
        configs=await self.db.configs()
        guilds={c['guild'] for c in configs}|{r['guild'] for r in await self.db.roles()}
        for guild_id in sorted(guilds):
            try:
                async with self.locks[guild_id]:
                    synced=await self._sync(guild_id)
                    config=await self.db.config(guild_id)
                    if not config['role']:
                        continue
                    events=await self.events(guild_id)
                    for event in events:
                        if not due_phases(event,time.time()):
                            continue
                        async with self.bot.war_locks[event['id']]:
                            current=await self.bot.store.snapshot(event['id'])
                            # La ronda u hora puede haber cambiado mientras se sincronizaban roles.
                            if current['round']!=event['round'] or current['starts_at']!=event['starts_at']:
                                continue
                            for phase in due_phases(current,time.time()):
                                await self.remind(current,phase,config,synced)
            except (discord.HTTPException,aiohttp.ClientError,asyncio.TimeoutError):
                log.warning('Recordatorio pendiente en servidor %s.',guild_id)

    async def remind(self,event,phase,config,synced):
        guild=self.bot.get_guild(event['guild'])
        if guild is None:
            return
        target=recipients(event)
        if not target:
            return
        channel=self.bot.get_channel(event['channel']) or await self.bot.fetch_channel(event['channel'])
        role=guild.get_role(config['role'])
        permissions=channel.permissions_for(guild.me)
        records=await self.db.roles(event['guild'])
        assigned={r['user'] for r in records if r['role']==config['role'] and r['applied']}
        role_ping=bool(synced and role and assigned==target and (role.mentionable or permissions.mention_everyone))
        label='Asedio' if event.get('kind')=='siege' else 'Node War'
        timing=(f"comienza <t:{event['starts_at']}:R>" if phase=='before' else '¡comienza ahora!')
        body=(f"**{label} #{event['round']} · {event['server']}** {timing}\n"
              f"Inicio: <t:{event['starts_at']}:F>\n"
              f"[Ver anuncio](https://discord.com/channels/{event['guild']}/{event['channel']}/{event['message']})")
        if role_ping:
            batches=[(f'<@&{role.id}>\n'+body,{'roles':[role.id],'users':[]})]
        else:
            users=sorted(target)
            batches=[(' '.join(f'<@{user}>' for user in users[offset:offset+50])+'\n'+body,
                      {'roles':[],'users':users[offset:offset+50]}) for offset in range(0,len(users),50)]
        # El lote inicial determina todos los destinatarios. Si ya se notificó
        # usando el rol, no enviar lotes extra cuando cambie la composición.
        rows=await self.db.outboxes(event,phase,batches)
        for row in rows:
            if phase not in due_phases(event,time.time()):
                break
            stored_mentions=json.loads(row['mentions'])
            if row['state'] not in ('sent','uncertain') and (
                (stored_mentions['roles'] and (not role_ping or stored_mentions['roles']!=[role.id])) or
                not set(stored_mentions['users']).issubset(target)
            ):
                # No repetir un aviso pendiente a una audiencia que ya cambió.
                await self.db.delivery(row['id'],'uncertain')
                continue
            await self.send_delivery(channel,row)

    async def send_delivery(self,channel,row):
        if row['state'] in ('sent','uncertain'):
            return
        nonce=f"mnw{row['id']}"
        if row['state']=='sending' and time.time()-(row['attempted_at'] or 0)>120:
            # Si la respuesta se perdió, buscar el nonce antes de volver a avisar.
            try:
                after=datetime.fromtimestamp((row['attempted_at'] or 0)-5,timezone.utc)
                async for message in channel.history(limit=100,after=after):
                    if str(message.nonce)==nonce and message.author.id==self.bot.user.id:
                        await self.db.delivery(row['id'],'sent',message.id)
                        return
            except discord.HTTPException:
                pass
            await self.db.delivery(row['id'],'uncertain')
            log.warning('Aviso %s sin confirmación de entrega; se omite el reenvío para no duplicar menciones.',row['id'])
            return
        await self.db.delivery(row['id'],'sending')
        mentions=json.loads(row['mentions'])
        try:
            message=await channel.send(row['content'],nonce=nonce,allowed_mentions=discord.AllowedMentions(
                everyone=False,replied_user=False,roles=[discord.Object(id=v) for v in mentions['roles']],
                users=[discord.Object(id=v) for v in mentions['users']]))
        except discord.HTTPException as error:
            if error.status<500:
                await self.db.delivery(row['id'],'pending')
            raise
        await self.db.delivery(row['id'],'sent',message.id)


class ParticipationRoleSelect(discord.ui.RoleSelect):
    def __init__(self, current):
        super().__init__(placeholder='Rol temporal de participantes confirmados',
            default_values=[discord.Object(id=current)] if current else [])

    async def callback(self,interaction):
        require_admin(interaction)
        self.view.role_id=self.values[0].id
        await interaction.response.edit_message(content=self.view.summary(),view=self.view,
                                                allowed_mentions=discord.AllowedMentions.none())


class ParticipationRoleView(PrivateView):
    def __init__(self,bot,owner,current):
        super().__init__(owner,admin=True)
        self.bot,self.current=bot,current
        self.role_id=current['role']
        self.add_item(ParticipationRoleSelect(self.role_id))

    def summary(self):
        role=f'<@&{self.role_id}>' if self.role_id else 'sin elegir'
        return (f'**Rol temporal:** {role}\nSolo para inscritos con cupo confirmado. '
                'Se retira al salir, finalizar la guerra o llegar al inicio +1 h (Node War) / +2 h (Asedio).\n'
                'Elige un rol exclusivo, sin asignaciones manuales ni permisos administrativos, distinto de CALLER. '
                'Machiavelli necesita Gestionar roles y estar por encima de ese rol.\n'
                'Avisos: 15 minutos antes y al inicio, en el canal del anuncio. Si el rol no se puede mencionar '
                'o hay participantes de otras guerras, se mencionará únicamente a los inscritos de esta guerra.')

    @discord.ui.button(label='Guardar rol',style=discord.ButtonStyle.success,row=1)
    async def save(self,interaction,button):
        require_admin(interaction)
        settings=await self.bot.store.settings(interaction.guild_id)
        validate_role(interaction.guild,interaction.guild.get_role(self.role_id),settings['caller_role'] if settings else None)
        await interaction.response.defer(ephemeral=True)
        service=self.bot.participation
        async with service.locks[interaction.guild_id]:
            await service.db.configure(interaction.guild_id,self.role_id,self.current['revision'])
            okay=await service._sync(interaction.guild_id)
        message='Rol temporal y recordatorios configurados.'
        if not okay:
            message+=' Hay actualizaciones pendientes de roles; revisa los permisos del bot.'
        await interaction.edit_original_response(content=message,view=None)
        self.stop()

    @discord.ui.button(label='Desactivar rol y avisos',row=1)
    async def disable(self,interaction,button):
        require_admin(interaction)
        await interaction.response.send_message('¿Desactivar el rol temporal y los avisos? Se retirarán los roles gestionados por el bot.',
            view=DisableParticipationView(self.bot,interaction.user.id,self.current),ephemeral=True)


class DisableParticipationView(PrivateView):
    def __init__(self,bot,owner,current):
        super().__init__(owner,admin=True)
        self.bot,self.current=bot,current

    @discord.ui.button(label='Confirmar desactivación',style=discord.ButtonStyle.danger)
    async def confirm(self,interaction,button):
        require_admin(interaction)
        await interaction.response.defer(ephemeral=True)
        service=self.bot.participation
        async with service.locks[interaction.guild_id]:
            await service.db.configure(interaction.guild_id,None,self.current['revision'])
            okay=await service._sync(interaction.guild_id)
        await interaction.edit_original_response(content='Rol y avisos desactivados.'+('' if okay else ' Retirada de roles pendiente; revisa los permisos.'),view=None)
        self.stop()

    @discord.ui.button(label='Cancelar')
    async def cancel(self,interaction,button):
        await interaction.response.edit_message(content='Cancelado.',view=None)
        self.stop()


def register_participation_commands(bot):
    @bot.tree.command(name='rolnode',description='Configura el rol temporal y los avisos para participantes confirmados')
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.check(require_admin)
    async def role_node(interaction:discord.Interaction):
        current=await bot.participation.db.config(interaction.guild_id)
        view=ParticipationRoleView(bot,interaction.user.id,current)
        message=view.summary()
        if interaction.guild_id in bot.participation.last_errors:
            message+='\n**Pendiente:** '+bot.participation.last_errors[interaction.guild_id]
        await interaction.response.send_message(message,view=view,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

    @bot.tree.command(name='ayuda',description='Muestra cómo usar Machiavelli y sus comandos')
    @app_commands.guild_only()
    async def help_command(interaction:discord.Interaction):
        embed=discord.Embed(title='Ayuda de Machiavelli',color=discord.Color.gold(),description=(
            '**Para participar:** pulsa Participar en el anuncio, elige rol y confirma. '
            'Si no hay cupo, quedas en espera. Puedes cambiar rol/clase o pulsar No participar antes del cierre.\n'
            '**/registro:** elegir, cambiar o quitar tu clase main opcional. No necesitas registrarte para participar.\n'
            '**/ausencia:** avisar cuántos días estarás fuera (0 para cancelar).\n'
            '**Cierre:** 30 minutos antes del inicio. **Ver lista** muestra a los inscritos.\n'
            'Si el servidor configura un rol temporal, lo reciben los confirmados y hay avisos 15 minutos antes y al inicio.'))
        if is_admin(interaction):
            embed.add_field(name='Configuración del servidor',inline=False,value=(
                '**/ausencias:** consultar ausencias vigentes y fechas de regreso.\n'
                '**/m setup:** canal de anuncios y rol CALLER.\n**/rolnode:** rol temporal y recordatorios.\n'
                '**/info:** introducción y panel informativo.\n**/ally:** alianza informativa.\n'
                '**/guerra:** gremios enemigos y duración.\n**/horarios:** días y hora común de Node War/asedio.\n'
                '**/boss:** jornadas y orden de bosses.'))
            embed.add_field(name='Administrar guerras',inline=False,value=(
                '**/nw crear:** servidor, tipo Node War/Asedio, fecha y cupos. Puedes escribir Hoy o Mañana '
                'si hay /horarios, o añadir la hora.\n**/nw editar:** horarios, tipo y cupos; usa el número de Anuncio del pie.\n'
                '**/nw cerrar:** cerrar inscripciones antes del plazo.\n'
                '**Guerra finalizada:** archiva y vacía la lista; **Preparar guerra** reutiliza el mensaje.\n'
                'El rol se retira al inicio +1 h en Node War o +2 h en Asedio; esto no finaliza automáticamente el anuncio.'))
        await interaction.response.send_message(embed=embed,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
