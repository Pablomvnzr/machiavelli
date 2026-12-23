import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from machiavelli.bot import build_bot
from machiavelli.domain import Store, ROLES
from machiavelli import absences as ui
from machiavelli.absences import AbsenceStore, AbsenceModal, AbsenceListView, ZONE, absence_end, duration_text


def interaction(user=7, guild=1, admin=False):
    return SimpleNamespace(user=SimpleNamespace(id=user), guild_id=guild,
        permissions=discord.Permissions(administrator=admin),
        response=SimpleNamespace(send_modal=AsyncMock(),send_message=AsyncMock(),defer=AsyncMock(),edit_message=AsyncMock(),is_done=lambda:True),
        followup=SimpleNamespace(send=AsyncMock()))


def test_absences_persist_isolate_and_expire_without_tasks(tmp_path):
    async def scenario():
        store=Store(tmp_path/'db.sqlite'); await store.init()
        db=AbsenceStore(store)
        now=int(datetime(2026,12,23,12,tzinfo=ZONE).timestamp())
        first=await db.set(1,7,21,0,now)
        await db.set(2,7,3,0,now)
        assert first['ends_at']==absence_end(now,21)
        assert (await db.active(1,now))[0]['days']==21
        assert (await db.active(2,now))[0]['days']==3
        restarted=Store(store.path); await restarted.init()
        assert (await AbsenceStore(restarted).get(1,7))==first
        assert len(await db.active(1,first['ends_at']-1))==1
        assert await db.active(1,first['ends_at'])==[]
        assert await db.active(99,now)==[]
    asyncio.run(scenario())


def test_update_cancel_stale_forms_and_validation(tmp_path):
    async def scenario():
        store=Store(tmp_path/'db.sqlite'); await store.init(); db=AbsenceStore(store)
        for days in (-1,366,1.5,True):
            with pytest.raises(ValueError):
                await db.set(1,7,days,0,1000)
        await db.set(1,7,21,0,1000)
        with pytest.raises(ValueError,match='cambió'):
            await db.set(1,7,0,0,1001)
        updated=await db.set(1,7,7,1,2000)
        assert updated['starts_at']==2000 and updated['days']==7
        cancelled=await db.set(1,7,0,2,2001)
        assert cancelled['revision']==3 and not await db.active(1,2001)
        with pytest.raises(ValueError):
            await db.set(1,7,21,1,2002)
        await db.set(1,7,3,3,2002)
        assert len(await db.active(1,2002))==1
    asyncio.run(scenario())


def test_calendar_days_and_week_labels():
    assert duration_text(21)=='3 semanas'
    assert duration_text(8)=='1 semana y 1 día'
    assert duration_text(1)=='1 día'
    now=int(datetime(2026,9,5,12,tzinfo=ZONE).timestamp())
    end=absence_end(now,1)
    assert datetime.fromtimestamp(end,ZONE).hour==12
    assert end-now==23*3600
    missing=int(datetime(2026,9,5,0,30,tzinfo=ZONE).timestamp())
    assert datetime.fromtimestamp(absence_end(missing,1),ZONE).strftime('%Y-%m-%d %H:%M')=='2026-09-06 01:30'


def test_self_service_modal_permissions_and_existing_signups_unchanged(tmp_path,monkeypatch):
    async def scenario():
        monkeypatch.setattr(ui,'time',SimpleNamespace(time=lambda:1000))
        bot=build_bot(str(tmp_path/'db.sqlite')); await bot.store.init()
        war=await bot.store.create(1,2,'Balenos1',5,dict.fromkeys(ROLES,1))
        await bot.store.respond(war,1,7,'DEFENSA')
        before=await bot.store.snapshot(war)
        cmd=bot.tree.get_command('ausencia')
        assert cmd.default_permissions is None and not cmd.checks
        i=interaction()
        await cmd.callback(i)
        modal=i.response.send_modal.call_args.args[0]
        assert isinstance(modal,AbsenceModal)
        modal.days._value='21'
        with pytest.raises(ValueError):
            await modal.on_submit(interaction(user=8))
        with pytest.raises(ValueError):
            await modal.on_submit(interaction(guild=2))
        await modal.on_submit(i)
        message=i.followup.send.call_args
        assert '3 semanas' in message.args[0] and message.kwargs['ephemeral']
        assert (await AbsenceStore(bot.store).get(1,7))['days']==21
        assert await bot.store.snapshot(war)==before
        await cmd.callback(i)
        modal=i.response.send_modal.call_args.args[0]
        assert modal.days.default=='21'
        modal.days._value='0'; await modal.on_submit(i)
        assert await AbsenceStore(bot.store).active(1,1000)==[]
        await bot.close()
    asyncio.run(scenario())


def test_admin_list_pagination_refresh_and_permissions(tmp_path,monkeypatch):
    async def scenario():
        clock=[1000]
        monkeypatch.setattr(ui,'time',SimpleNamespace(time=lambda:clock[0]))
        bot=build_bot(str(tmp_path/'db.sqlite')); await bot.store.init()
        db=AbsenceStore(bot.store)
        for user in range(1,24):
            await db.set(1,user,21,0,1000)
        await db.set(2,99,3,0,1000)
        cmd=bot.tree.get_command('ausencias')
        assert cmd.default_permissions.administrator
        with pytest.raises(discord.app_commands.MissingPermissions):
            cmd.checks[0](interaction())
        i=interaction(admin=True)
        await cmd.callback(i)
        result=i.response.send_message.call_args.kwargs
        assert result['ephemeral'] and not result['allowed_mentions'].users
        view=result['view']; embed=result['embed']
        assert len(embed.fields)==10 and '23' in embed.title
        assert '3 semanas' in embed.fields[0].name and '<@1>' in embed.fields[0].value
        assert view.previous.disabled and not view.next_page.disabled
        with pytest.raises(discord.app_commands.MissingPermissions):
            await view.refresh.callback(interaction())
        await view.next_page.callback(i)
        assert view.index==1
        await view.next_page.callback(i)
        embed=i.response.edit_message.call_args.kwargs['embed']
        assert len(embed.fields)==3 and view.next_page.disabled
        assert len(embed)<6000 and all(len(f.value)<=1024 for f in embed.fields)
        # El listado se vuelve a consultar: cancelaciones/vencimientos no quedan pegados en una página.
        clock[0]=absence_end(1000,21)
        await view.refresh.callback(i)
        embed=i.response.edit_message.call_args.kwargs['embed']
        assert not embed.fields and view.index==0 and 'No hay' in embed.description
        await bot.close()
    asyncio.run(scenario())
