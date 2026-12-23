import asyncio
import sqlite3
from types import SimpleNamespace

import pytest

from machiavelli import domain
from machiavelli.bot import build_bot, TotalModal, EditDeadlineModal
from machiavelli.domain import Store, ROLES, parse_deadline, registration_close

CAPS = dict.fromkeys(ROLES, 1)


def test_thirty_minutes_can_cross_date_boundary():
    start = parse_deadline('21/12/2090 00:10')
    assert registration_close(start) == parse_deadline('20/12/2090 23:40')


def test_create_prepare_and_exact_boundary(tmp_path, monkeypatch):
    async def scenario():
        clock=[1000]
        monkeypatch.setattr(domain,'time',SimpleNamespace(time=lambda:clock[0]))
        store=Store(tmp_path/'db.sqlite')
        await store.init()
        war=await store.create(1,2,'Balenos1',5,CAPS,closes_at=999999,starts_at=4000)
        await store.bind(war,123)
        assert (await store.snapshot(war))['closes_at']==2200
        clock[0]=2199
        await store.respond(war,1,7,'DEFENSA')
        clock[0]=2200
        for user,role in [(8,'DEFENSA'),(7,None),(7,'BANDERA')]:
            with pytest.raises(ValueError,match='no está abierta'):
                await store.respond(war,1,user,role)
        assert await store.close_due()==[war]
        await store.finish(war,1,1)
        await store.prepare(war,1,2,'Ulukita1',5,CAPS,5000,closes_at=999999)
        event=await store.snapshot(war)
        assert event['closes_at']==3200 and not event['closed']
    asyncio.run(scenario())


def test_edit_recalculates_and_cannot_override_cutoff(tmp_path,monkeypatch):
    async def scenario():
        monkeypatch.setattr(domain,'time',SimpleNamespace(time=lambda:1000))
        store=Store(tmp_path/'db.sqlite'); await store.init()
        war=await store.create(1,2,'Balenos1',5,CAPS,starts_at=5000)
        await store.bind(war,123)
        await store.edit(war,1,starts_at=6000)
        assert (await store.snapshot(war))['closes_at']==4200
        await store.edit(war,1,closes_at=None)
        assert (await store.snapshot(war))['closes_at']==4200
        await store.edit(war,1,starts_at=2500)
        event=await store.snapshot(war)
        assert event['closed'] and event['closes_at']==700
        with pytest.raises(ValueError,match='30 minutos'):
            await store.edit(war,1,reopen=True)
        with pytest.raises(ValueError):
            await store.edit(war,1,starts_at=None)
        await store.edit(war,1,starts_at=6000)
        assert (await store.snapshot(war))['closed']
        await store.edit(war,1,reopen=True)
        assert not (await store.snapshot(war))['closed']
    asyncio.run(scenario())


def test_creation_within_closing_window_is_closed(tmp_path,monkeypatch):
    async def scenario():
        monkeypatch.setattr(domain,'time',SimpleNamespace(time=lambda:1000))
        store=Store(tmp_path/'db.sqlite'); await store.init()
        war=await store.create(1,2,'Balenos1',5,CAPS,starts_at=2800)
        await store.bind(war,123)
        assert (await store.snapshot(war))['closed']
        await store.finish(war,1,1)
        await store.prepare(war,1,2,'Balenos1',5,CAPS,2000)
        assert (await store.snapshot(war))['closed']
    asyncio.run(scenario())


def test_migration_and_ui_remove_manual_deadline(tmp_path,monkeypatch):
    async def scenario():
        monkeypatch.setattr(domain,'time',SimpleNamespace(time=lambda:1000))
        bot=build_bot(str(tmp_path/'db.sqlite')); await bot.store.init()
        war=await bot.store.create(1,2,'Balenos1',5,CAPS,starts_at=2500)
        await bot.store.bind(war,123)
        with sqlite3.connect(bot.store.path) as db:
            db.execute('UPDATE wars SET closes_at=99999,closed=0 WHERE id=?',(war,))
        await bot.store.init()
        event=await bot.store.snapshot(war)
        assert event['closes_at']==700 and event['closed']
        assert len(TotalModal(bot,'Balenos1').children)==2
        edit=EditDeadlineModal(bot,event)
        assert len(edit.children)==2 and edit.start.required
        assert not hasattr(edit,'deadline')
        await bot.close()
    asyncio.run(scenario())
