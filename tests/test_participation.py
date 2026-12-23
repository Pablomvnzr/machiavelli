import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from machiavelli import domain, participation as mod
from machiavelli.bot import build_bot, TotalModal, CapacityModal, EditDeadlineModal, announcement
from machiavelli.domain import ROLES, war_end
from machiavelli.participation import ParticipationService, ParticipationRoleView, validate_role, due_phases

CAPS=dict.fromkeys(ROLES,1)


class Role:
    def __init__(self,id=10,position=1,permissions=None):
        self.id,self.position=id,position
        self.permissions=permissions or discord.Permissions.none()
        self.managed=False; self.name='Participando'; self.mentionable=True
    def is_default(self):
        return False
    def __ge__(self,other):
        return self.position>=other.position


class Member:
    def __init__(self,id):
        self.id=id; self.roles=[]
        self.add_roles=AsyncMock(side_effect=self.add)
        self.remove_roles=AsyncMock(side_effect=self.remove)
    async def add(self,role,**kwargs):
        if not any(r.id==role.id for r in self.roles): self.roles.append(role)
    async def remove(self,role,**kwargs):
        self.roles=[r for r in self.roles if r.id!=role.id]


async def setup(tmp_path,monkeypatch,kind='node'):
    clock=[1000]
    monkeypatch.setattr(domain,'time',SimpleNamespace(time=lambda:clock[0]))
    monkeypatch.setattr(mod,'time',SimpleNamespace(time=lambda:clock[0]))
    bot=build_bot(str(tmp_path/'db.sqlite')); await bot.store.init()
    role=Role(); other=Role(11)
    members={user:Member(user) for user in range(1,202)}
    guild=SimpleNamespace(id=1,me=SimpleNamespace(top_role=Role(100,100),guild_permissions=discord.Permissions(manage_roles=True)),
        get_role=lambda id:{10:role,11:other}.get(id),fetch_member=AsyncMock(side_effect=lambda id:members[id]))
    channel=SimpleNamespace(permissions_for=lambda _:discord.Permissions(view_channel=True,send_messages=True),
                            send=AsyncMock(return_value=SimpleNamespace(id=999)))
    bot.get_guild=lambda id:guild if id==1 else None
    bot.get_channel=lambda id:channel
    await bot.participation.db.configure(1,10,0)
    war=await bot.store.create(1,20,'Balenos1',5,CAPS,starts_at=5000,kind=kind)
    await bot.store.bind(war,123)
    return bot,war,clock,guild,channel,members,role


def has(member,role=10):
    return any(r.id==role for r in member.roles)


def interaction(guild,admin=True):
    return SimpleNamespace(user=SimpleNamespace(id=7),guild_id=1,guild=guild,
        permissions=discord.Permissions(administrator=admin),
        response=SimpleNamespace(send_message=AsyncMock(),send_modal=AsyncMock(),edit_message=AsyncMock(),
                                 defer=AsyncMock(),is_done=lambda:True),
        followup=SimpleNamespace(send=AsyncMock()),edit_original_response=AsyncMock())


def test_confirmed_only_leave_promotes_waiting_and_finish_cleans(tmp_path,monkeypatch):
    async def scenario():
        bot,war,clock,guild,channel,members,role=await setup(tmp_path,monkeypatch)
        assert await bot.store.respond(war,1,7,'DEFENSA')=='yes'
        assert await bot.store.respond(war,1,8,'DEFENSA')=='waiting'
        await bot.participation.sync_guild(1)
        assert has(members[7]) and not has(members[8])
        await bot.store.respond(war,1,7)
        await bot.participation.sync_guild(1)
        assert not has(members[7]) and has(members[8])
        await bot.store.finish(war,1,1)
        await bot.participation.sync_guild(1)
        assert not has(members[8]) and await bot.participation.db.roles(1)==[]
        await bot.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('kind,duration',[('node',3600),('siege',7200)])
def test_two_notices_once_and_automatic_removal(tmp_path,monkeypatch,kind,duration):
    async def scenario():
        bot,war,clock,guild,channel,members,role=await setup(tmp_path,monkeypatch,kind)
        await bot.store.respond(war,1,7,'DEFENSA')
        await bot.participation.tick()
        assert has(members[7]) and channel.send.await_count==0
        clock[0]=4099; await bot.participation.tick()
        assert channel.send.await_count==0
        clock[0]=4100; await bot.participation.tick(); await bot.participation.tick()
        assert channel.send.await_count==1
        sent=channel.send.call_args
        assert '<@&10>' in sent.args[0]
        assert [r.id for r in sent.kwargs['allowed_mentions'].roles]==[10]
        assert not sent.kwargs['allowed_mentions'].everyone
        assert 'mnw' in sent.kwargs['nonce']
        # Reiniciar el servicio no duplica el primer aviso.
        bot.participation=ParticipationService(bot)
        await bot.participation.tick()
        assert channel.send.await_count==1
        clock[0]=5000; await bot.participation.tick(); await bot.participation.tick()
        assert channel.send.await_count==2 and 'comienza ahora' in channel.send.call_args.args[0]
        clock[0]=5000+duration-1; await bot.participation.tick()
        assert has(members[7])
        clock[0]+=1; await bot.participation.tick()
        assert not has(members[7])
        event=await bot.store.snapshot(war)
        assert not event['finished'] and len(event['signups'])==1
        assert war_end(event)==5000+duration
        await bot.close()
    asyncio.run(scenario())


def test_shared_role_does_not_ping_other_wars_and_keeps_other_claim(tmp_path,monkeypatch):
    async def scenario():
        bot,war,clock,guild,channel,members,role=await setup(tmp_path,monkeypatch)
        other=await bot.store.create(1,20,'Ulukita1',5,CAPS,starts_at=9000)
        await bot.store.bind(other,124)
        await bot.store.respond(war,1,7,'DEFENSA')
        await bot.store.respond(other,1,8,'DEFENSA')
        await bot.store.respond(other,1,7,'MAIN BALL')
        clock[0]=4100; await bot.participation.tick()
        content=channel.send.call_args.args[0]
        assert '<@7>' in content and '<@8>' not in content and '<@&10>' not in content
        assert has(members[7]) and has(members[8])
        clock[0]=8600; await bot.participation.tick()
        assert has(members[7]) and has(members[8])
        await bot.store.finish(other,1,1); await bot.participation.sync_guild(1)
        assert not has(members[7]) and not has(members[8])
        await bot.close()
    asyncio.run(scenario())


def test_role_change_and_disable_clean_old_roles(tmp_path,monkeypatch):
    async def scenario():
        bot,war,clock,guild,channel,members,role=await setup(tmp_path,monkeypatch)
        await bot.store.respond(war,1,7,'DEFENSA')
        await bot.participation.sync_guild(1)
        await bot.participation.db.configure(1,11,1)
        await bot.participation.sync_guild(1)
        assert not has(members[7],10) and has(members[7],11)
        await bot.participation.db.configure(1,None,2)
        await bot.participation.tick()
        assert not has(members[7],11)
        clock[0]=4100; await bot.participation.tick()
        channel.send.assert_not_awaited()
        with pytest.raises(ValueError,match='administrador'):
            await bot.participation.db.configure(1,10,1)
        await bot.close()
    asyncio.run(scenario())


def test_failed_role_operation_retries_and_cleanup_survives_restart(tmp_path,monkeypatch):
    async def scenario():
        bot,war,clock,guild,channel,members,role=await setup(tmp_path,monkeypatch)
        await bot.store.respond(war,1,7,'DEFENSA')
        denied=discord.Forbidden(SimpleNamespace(status=403,reason='Forbidden'),{'code':50013,'message':'Missing Permissions'})
        members[7].add_roles.side_effect=denied
        assert not await bot.participation.sync_guild(1)
        assert (await bot.participation.db.roles(1))[0]['applied']==0
        members[7].add_roles.side_effect=members[7].add
        bot.participation=ParticipationService(bot)
        assert await bot.participation.sync_guild(1)
        assert has(members[7])
        clock[0]=8600
        members[7].remove_roles.side_effect=denied
        assert not await bot.participation.sync_guild(1)
        assert await bot.participation.db.roles(1)
        members[7].remove_roles.side_effect=members[7].remove
        bot.participation=ParticipationService(bot)
        assert await bot.participation.sync_guild(1)
        assert not has(members[7])
        await bot.close()
    asyncio.run(scenario())


def test_permissions_hierarchy_and_admin_views(tmp_path,monkeypatch):
    async def scenario():
        bot,war,clock,guild,channel,members,role=await setup(tmp_path,monkeypatch)
        view=ParticipationRoleView(bot,7,await bot.participation.db.config(1))
        denied=interaction(guild,False)
        with pytest.raises(discord.app_commands.MissingPermissions):
            bot.tree.get_command('rolnode').checks[0](denied)
        with pytest.raises(discord.app_commands.MissingPermissions):
            await view.save.callback(denied)
        with pytest.raises(ValueError,match='CALLER'):
            validate_role(guild,role,10)
        role.permissions=discord.Permissions(administrator=True)
        with pytest.raises(ValueError,match='administración'):
            validate_role(guild,role)
        role.permissions=discord.Permissions.none(); role.position=100
        with pytest.raises(ValueError,match='encima'):
            validate_role(guild,role)
        role.position=1; guild.me.guild_permissions=discord.Permissions.none()
        with pytest.raises(ValueError,match='Gestionar roles'):
            validate_role(guild,role)
        guild.me.guild_permissions=discord.Permissions(manage_roles=True)
        i=interaction(guild)
        await view.save.callback(i)
        assert (await bot.participation.db.config(1))['revision']==2
        # Ayuda pública para usuarios; solo el admin ve comandos administrativos.
        cmd=bot.tree.get_command('ayuda')
        assert not cmd.checks and cmd.default_permissions is None
        await cmd.callback(denied)
        assert not denied.response.send_message.call_args.kwargs['embed'].fields
        await cmd.callback(i)
        assert len(i.response.send_message.call_args.kwargs['embed'].fields)==2
        await bot.close()
    asyncio.run(scenario())


def test_rescheduling_invalidates_old_notice_and_changes_cleanup(tmp_path,monkeypatch):
    async def scenario():
        bot,war,clock,guild,channel,members,role=await setup(tmp_path,monkeypatch)
        await bot.store.respond(war,1,7,'DEFENSA')
        clock[0]=4100; await bot.participation.tick()
        assert channel.send.await_count==1
        await bot.store.edit(war,1,starts_at=10000,kind='siege',expected_round=1)
        clock[0]=5000; await bot.participation.tick()
        assert channel.send.await_count==1
        clock[0]=9100; await bot.participation.tick()
        assert channel.send.await_count==2 and 'Asedio' in channel.send.call_args.args[0]
        clock[0]=13600; await bot.participation.tick()
        assert has(members[7])
        clock[0]=17200; await bot.participation.tick()
        assert not has(members[7])
        await bot.close()
    asyncio.run(scenario())


def test_late_restart_does_not_send_stale_notices(tmp_path,monkeypatch):
    async def scenario():
        bot,war,clock,guild,channel,members,role=await setup(tmp_path,monkeypatch)
        await bot.store.respond(war,1,7,'DEFENSA')
        await bot.participation.sync_guild(1)
        clock[0]=9000
        bot.participation=ParticipationService(bot)
        await bot.participation.tick()
        assert not has(members[7])
        channel.send.assert_not_awaited()
        event=await bot.store.snapshot(war)
        assert due_phases(event,4999)==['before']
        assert due_phases(event,5000)==['start']
        assert due_phases(event,5300)==[]
        await bot.close()
    asyncio.run(scenario())


def test_unmentionable_role_uses_only_confirmed_mentions(tmp_path,monkeypatch):
    async def scenario():
        bot,war,clock,guild,channel,members,role=await setup(tmp_path,monkeypatch)
        role.mentionable=False
        await bot.store.respond(war,1,7,'DEFENSA')
        await bot.store.respond(war,1,8,'DEFENSA')
        clock[0]=4100; await bot.participation.tick()
        call=channel.send.call_args
        assert '<@7>' in call.args[0] and '<@8>' not in call.args[0]
        assert [u.id for u in call.kwargs['allowed_mentions'].users]==[7]
        assert not call.kwargs['allowed_mentions'].roles
        await bot.close()
    asyncio.run(scenario())


def test_http_failure_retries_with_same_nonce_and_no_duplicate(tmp_path,monkeypatch):
    async def scenario():
        bot,war,clock,guild,channel,members,role=await setup(tmp_path,monkeypatch)
        await bot.store.respond(war,1,7,'DEFENSA')
        failure=discord.Forbidden(SimpleNamespace(status=403,reason='Forbidden'),{'code':50013,'message':'Missing Permissions'})
        channel.send.side_effect=[failure,SimpleNamespace(id=999)]
        clock[0]=4100; await bot.participation.tick(); await bot.participation.tick(); await bot.participation.tick()
        assert channel.send.await_count==2
        assert channel.send.call_args_list[0].kwargs['nonce']==channel.send.call_args_list[1].kwargs['nonce']
        async with bot.store.transaction() as db:
            rows=await (await db.execute('SELECT state,message FROM war_reminders')).fetchall()
        assert len(rows)==1 and rows[0]['state']=='sent' and rows[0]['message']==999
        await bot.close()
    asyncio.run(scenario())


def test_siege_type_flows_through_creation_and_edit_forms(tmp_path,monkeypatch):
    async def scenario():
        bot,war,clock,guild,channel,members,role=await setup(tmp_path,monkeypatch)
        modal=TotalModal(bot,'Balenos1')
        modal.kind._value='Asedio'; modal.total._value='5'; modal.start._value='20/12/2090 21:00'
        i=interaction(guild)
        await modal.on_submit(i)
        view=i.response.send_message.call_args.kwargs['view']
        assert view.kind=='siege'
        await view.configure.callback(i)
        caps=i.response.send_modal.call_args.args[0]
        for field in caps.children: field._value='1'
        await caps.on_submit(i)
        publish=i.response.send_message.call_args.kwargs['view']
        assert publish.kind=='siege'
        assert 'Asedio' in i.response.send_message.call_args.kwargs['embed'].title
        event=await bot.store.snapshot(war)
        edit=EditDeadlineModal(bot,event)
        assert edit.kind.default=='Node War'
        await bot.store.finish(war,1,1)
        await bot.store.prepare(war,1,2,'Balenos1',5,CAPS,10000,kind='siege')
        event=await bot.store.snapshot(war)
        assert war_end(event)==17200 and 'Asedio' in announcement(event).title
        await bot.close()
    asyncio.run(scenario())


def test_lost_send_response_recovers_nonce_from_history_without_reping(tmp_path,monkeypatch):
    async def scenario():
        bot,war,clock,guild,channel,members,role=await setup(tmp_path,monkeypatch)
        bot._connection.user=SimpleNamespace(id=42)
        await bot.store.respond(war,1,7,'DEFENSA')
        channel.send.side_effect=asyncio.TimeoutError()
        clock[0]=4100; await bot.participation.tick()
        nonce=channel.send.call_args.kwargs['nonce']
        async def history(**kwargs):
            yield SimpleNamespace(nonce=nonce,id=777,author=SimpleNamespace(id=42))
        channel.history=history
        clock[0]=4221
        bot.participation=ParticipationService(bot)
        await bot.participation.tick()
        assert channel.send.await_count==1
        async with bot.store.transaction() as db:
            row=await (await db.execute('SELECT state,message FROM war_reminders')).fetchone()
        assert row['state']=='sent' and row['message']==777
        await bot.close()
    asyncio.run(scenario())


def test_large_direct_mentions_split_and_persist_all_batches(tmp_path,monkeypatch):
    async def scenario():
        bot,war,clock,guild,channel,members,role=await setup(tmp_path,monkeypatch)
        role.mentionable=False
        caps=dict.fromkeys(ROLES,0); caps['MAIN BALL']=120
        await bot.store.edit(war,1,caps=caps)
        for user in range(1,121):
            await bot.store.respond(war,1,user,'MAIN BALL')
        clock[0]=4100; await bot.participation.tick(); await bot.participation.tick()
        assert channel.send.await_count==3
        mentioned=[]
        for call in channel.send.call_args_list:
            assert len(call.args[0])<=2000
            mentioned.extend(u.id for u in call.kwargs['allowed_mentions'].users)
        assert sorted(mentioned)==list(range(1,121))
        await bot.close()
    asyncio.run(scenario())


def test_cap_changes_and_unrelated_guilds_do_not_leak_roles(tmp_path,monkeypatch):
    async def scenario():
        bot,war,clock,guild,channel,members,role=await setup(tmp_path,monkeypatch)
        await bot.store.respond(war,1,7,'DEFENSA')
        await bot.store.respond(war,1,8,'DEFENSA')
        await bot.participation.sync_guild(1)
        caps=dict(CAPS); caps['DEFENSA']=2
        await bot.store.edit(war,1,caps=caps); await bot.participation.sync_guild(1)
        assert has(members[7]) and has(members[8])
        caps['DEFENSA']=1
        await bot.store.edit(war,1,caps=caps); await bot.participation.sync_guild(1)
        assert has(members[7]) and not has(members[8])
        other=await bot.store.create(2,20,'Balenos1',5,CAPS,starts_at=5000)
        await bot.store.bind(other,456)
        await bot.store.respond(other,2,9,'DEFENSA')
        await bot.participation.sync_guild(1)
        assert not has(members[9])
        await bot.close()
    asyncio.run(scenario())


def test_pending_notice_does_not_reuse_role_after_audience_changes(tmp_path,monkeypatch):
    async def scenario():
        bot,war,clock,guild,channel,members,role=await setup(tmp_path,monkeypatch)
        await bot.store.respond(war,1,7,'DEFENSA')
        failure=discord.Forbidden(SimpleNamespace(status=403,reason='Forbidden'),{'code':50013,'message':'Missing Permissions'})
        channel.send.side_effect=failure
        clock[0]=4100; await bot.participation.tick()
        other=await bot.store.create(1,20,'Balenos1',5,CAPS,starts_at=9000)
        await bot.store.bind(other,456)
        await bot.store.respond(other,1,8,'DEFENSA')
        channel.send.side_effect=None
        await bot.participation.tick()
        assert channel.send.await_count==1  # no mencionar el rol, ahora incluye otra guerra
        await bot.close()
    asyncio.run(scenario())
