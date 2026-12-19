import asyncio
import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from machiavelli import domain
from machiavelli.domain import Store, ROLES, parse_deadline
from machiavelli.bot import build_bot, announcement, RosterView, TotalModal, WarView


def test_parse_deadline_chile():
    assert parse_deadline('') is None
    stamp = parse_deadline('20/12/2026 21:30', now=0)
    assert datetime.fromtimestamp(stamp, timezone.utc) == datetime(2026, 12, 21, 0, 30, tzinfo=timezone.utc)
    for value in ('ayer', '31/02/2026 21:30', '20/12/2026 25:00'):
        with pytest.raises(ValueError):
            parse_deadline(value, now=0)
    with pytest.raises(ValueError, match='futuro'):
        parse_deadline('20/12/2026 21:30', now=stamp)
    for value in ('06/09/2026 00:30', '04/04/2026 23:30'):
        with pytest.raises(ValueError, match='cambio de horario'):
            parse_deadline(value, now=0)


def test_exact_deadline_rejects_all_changes_and_survives_restart(tmp_path, monkeypatch):
    async def scenario():
        clock = [1000]
        monkeypatch.setattr(domain, 'time', SimpleNamespace(time=lambda: clock[0]))
        store = Store(tmp_path / 'deadline.sqlite')
        await store.init()
        war = await store.create(1, 2, 'Balenos1', 5, dict.fromkeys(ROLES, 1), 1100)
        await store.bind(war, 100)
        for user in (1, 2):
            await store.register(1, user, 'Familia')
        clock[0] = 1099
        assert await store.respond(war, 1, 1, 'DEFENSA') == 'yes'
        clock[0] = 1100
        # No depender del siguiente tick del temporizador.
        for user, role in ((2, 'DEFENSA'), (1, None), (1, 'MAIN BALL'), (1, 'DEFENSA')):
            with pytest.raises(ValueError, match='no está abierta'):
                await store.respond(war, 1, user, role, class_name='Shai')
        assert len((await store.snapshot(war))['signups']) == 1
        reopened = Store(store.path)
        await reopened.init()
        assert (await reopened.snapshot(war))['closes_at'] == 1100
        assert await reopened.close_due() == [war]
        assert await reopened.close_due() == []
        assert (await reopened.snapshot(war))['closed'] == 1
        with pytest.raises(ValueError, match='ya pasó'):
            await reopened.create(1, 2, 'Balenos1', 5, dict.fromkeys(ROLES, 1), 1100)
    asyncio.run(scenario())


def test_existing_database_migration_and_unscheduled_wars(tmp_path):
    path = tmp_path / 'legacy.sqlite'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE wars (id INTEGER PRIMARY KEY, guild INTEGER NOT NULL, channel INTEGER NOT NULL, message INTEGER UNIQUE, server TEXT NOT NULL, required INTEGER NOT NULL, caps TEXT NOT NULL, closed INTEGER NOT NULL DEFAULT 0)')
        db.execute("INSERT INTO wars VALUES (1,1,2,100,'Balenos1',1,'{}',0)")
    async def scenario():
        store = Store(path)
        await store.init()
        await store.init()
        assert (await store.snapshot(1))['closes_at'] is None
        assert await store.close_due() == []
        assert len(await store.wars()) == 1
    asyncio.run(scenario())


def test_timer_closes_and_refreshes_and_restores_closed_buttons(tmp_path, monkeypatch):
    async def scenario():
        monkeypatch.setattr(domain, 'time', SimpleNamespace(time=lambda: 1000))
        bot = build_bot(str(tmp_path / 'timer.sqlite'))
        await bot.store.init()
        war = await bot.store.create(1, 2, 'Balenos1', 5, dict.fromkeys(ROLES, 1), 1100)
        await bot.store.bind(war, 100)
        monkeypatch.setattr(domain, 'time', SimpleNamespace(time=lambda: 1200))
        bot.refresh = AsyncMock(return_value=True)
        await bot.retry_updates()
        bot.refresh.assert_awaited_once_with(war)
        assert (await bot.store.snapshot(war))['closed']
        restarted = build_bot(bot.store.path)
        restarted.tree.sync = AsyncMock()
        restarted.retry_updates.start = MagicMock()
        await restarted.setup_hook()
        assert war in restarted.dirty
        views = [v for v in restarted.persistent_views if isinstance(v, WarView)]
        assert len(views) == 1
        assert all(item.disabled == (not item.custom_id.endswith((':list', ':finish'))) for item in views[0].children)
        await restarted.close()
        await bot.close()
    asyncio.run(scenario())


def test_mentions_and_paged_roster():
    async def scenario():
        event = {'id': 1, 'server': 'Balenos1', 'required': 200, 'caps': dict.fromkeys(ROLES, 40),
                 'closed': 0, 'closes_at': 9999999999,
                 'signups': [{'user': 123456789012345000 + n, 'family': 'NEVER_SHOW_FAMILY',
                              'role': 'MAIN BALL' if n < 99 else None, 'class': 'Shai', 'main': None,
                              'status': ('yes' if n < 40 else 'waiting') if n < 99 else 'no'} for n in range(100)]}
        embed = announcement(event)
        values = '\n'.join(f.value for f in embed.fields)
        assert '<@123456789012345000>' in values
        assert '<@123456789012345099>' in values
        assert 'NEVER_SHOW_FAMILY' not in values
        assert '<t:9999999999:F>' in embed.description
        assert len(embed) <= 6000
        view = RosterView(1, event)
        all_pages = '\n'.join(text for _, text in view.pages)
        assert 'NEVER_SHOW_FAMILY' not in all_pages
        for n in range(100):
            assert all_pages.count(f'<@{123456789012345000+n}>') == 1
        assert all(len(text) < 4096 for _, text in view.pages)
        first = view.page()
        assert view.previous.disabled
        assert not view.next_page.disabled
        i = SimpleNamespace(response=SimpleNamespace(edit_message=AsyncMock()))
        await view.next_page.callback(i)
        assert view.index == 1
        assert i.response.edit_message.call_args.kwargs['allowed_mentions'].users is False
    asyncio.run(scenario())


def test_wizard_carries_deadline(tmp_path, monkeypatch):
    from machiavelli import bot as ui
    async def scenario():
        monkeypatch.setattr(ui, 'is_admin', lambda i: True)
        bot = build_bot(str(tmp_path / 'wizard.sqlite'))
        modal = TotalModal(bot, 'Balenos1')
        modal.total._value = '5'
        modal.start._value = '20/12/2090 22:00'
        modal.deadline._value = '20/12/2090 21:30'
        i = SimpleNamespace(user=SimpleNamespace(id=1), response=SimpleNamespace(send_message=AsyncMock(), send_modal=AsyncMock()))
        await modal.on_submit(i)
        capacity = i.response.send_message.call_args.kwargs['view']
        assert capacity.closes_at == parse_deadline('20/12/2090 21:30')
        await capacity.configure.callback(i)
        caps_modal = i.response.send_modal.call_args.args[0]
        for item in caps_modal.children:
            item._value = '1'
        await caps_modal.on_submit(i)
        publish = i.response.send_message.call_args.kwargs['view']
        assert publish.closes_at == capacity.closes_at
        assert f'<t:{publish.closes_at}:F>' in i.response.send_message.call_args.kwargs['embed'].description
        await bot.close()
    asyncio.run(scenario())
