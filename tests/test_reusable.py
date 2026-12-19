import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from machiavelli import bot as ui, domain
from machiavelli.domain import Store, ROLES, parse_deadline

CAPS = dict.fromkeys(ROLES, 1)
START = parse_deadline('20/12/2090 22:00')
CLOSE = parse_deadline('20/12/2090 21:30')


async def setup(path):
    store = Store(path)
    await store.init()
    war = await store.create(1, 2, 'Balenos1', 5, CAPS, CLOSE, START)
    await store.bind(war, 123)
    await store.register(1, 7, 'Auditore', 'Shai')
    await store.respond(war, 1, 7, 'DEFENSA', 'Bruja', expected_round=1)
    return store, war


def interaction(admin=True):
    return SimpleNamespace(
        user=SimpleNamespace(id=7), guild_id=1,
        permissions=discord.Permissions(administrator=admin),
        response=SimpleNamespace(send_message=AsyncMock(), send_modal=AsyncMock(),
                                 edit_message=AsyncMock(), defer=AsyncMock(), is_done=lambda: True),
        followup=SimpleNamespace(send=AsyncMock()),
        channel=SimpleNamespace(send=AsyncMock()), edit_original_response=AsyncMock())


def test_finish_archives_and_prepare_preserves_message(tmp_path):
    async def scenario():
        store, war = await setup(tmp_path / 'db.sqlite')
        original = await store.snapshot(war)
        assert await store.finish(war, 1, 1) == 2
        pending = await store.snapshot(war)
        assert pending['finished'] and pending['closed']
        assert pending['signups'] == [] and pending['round'] == 2
        assert pending['starts_at'] is None and pending['closes_at'] is None
        assert await store.history(war, 1) == [original]
        assert await store.history(war, 99) == []
        assert (await store.profile(1, 7))['family'] == 'Auditore'
        caps = dict.fromkeys(ROLES, 2)
        await store.prepare(war, 1, 2, 'Ulukita1', 10, caps, START, CLOSE)
        current = await store.snapshot(war)
        assert (current['message'], current['channel'], current['id']) == (123, 2, war)
        assert current['round'] == 2 and current['server'] == 'Ulukita1'
        assert current['caps'] == caps and current['required'] == 10
        assert not current['finished'] and not current['closed'] and not current['signups']
        await store.respond(war, 1, 7, 'BANDERA', expected_round=2)
        assert await store.finish(war, 1, 2) == 3
        assert len(await store.history(war, 1)) == 2
    asyncio.run(scenario())


def test_duplicate_and_stale_actions_cannot_affect_new_round(tmp_path):
    async def scenario():
        store, war = await setup(tmp_path / 'db.sqlite')
        before = await store.snapshot(war)
        with pytest.raises(ValueError):
            await store.finish(war, 99, 1)
        assert await store.snapshot(war) == before
        outcomes = await asyncio.gather(store.finish(war, 1, 1), store.finish(war, 1, 1), return_exceptions=True)
        assert sum(isinstance(r, ValueError) for r in outcomes) == 1
        assert (await store.snapshot(war))['round'] == 2
        outcomes = await asyncio.gather(*[store.prepare(war, 1, 2, 'Ulukita1', 5, CAPS, START, CLOSE) for _ in range(2)], return_exceptions=True)
        assert sum(isinstance(r, ValueError) for r in outcomes) == 1
        before = await store.snapshot(war)
        actions = [store.respond(war, 1, 7, 'DEFENSA', expected_round=1),
                   store.respond(war, 1, 7, expected_round=1),
                   store.edit(war, 1, caps=dict.fromkeys(ROLES, 2), expected_round=1),
                   store.edit(war, 1, closes_at=None, expected_round=1),
                   store.close(war, 1, expected_round=1), store.finish(war, 1, 1)]
        for action in actions:
            with pytest.raises(ValueError, match='cambió'):
                await action
        assert await store.snapshot(war) == before
        assert len(await store.history(war, 1)) == 1
    asyncio.run(scenario())


def test_schedule_validation_and_automatic_close_does_not_finish(tmp_path, monkeypatch):
    async def scenario():
        store, war = await setup(tmp_path / 'db.sqlite')
        before = await store.snapshot(war)
        with pytest.raises(ValueError):
            await store.edit(war, 1, starts_at=CLOSE-60, expected_round=1)
        assert await store.snapshot(war) == before
        monkeypatch.setattr(domain, 'time', SimpleNamespace(time=lambda: CLOSE))
        assert await store.close_due() == [war]
        closed = await store.snapshot(war)
        assert closed['round'] == 1 and not closed['finished']
        assert closed['signups'] == before['signups']
        assert await store.history(war, 1) == []
        await store.finish(war, 1, 1)
        pending = await store.snapshot(war)
        for start, end in [(None, None), (CLOSE-1, None), (START, START+60)]:
            with pytest.raises(ValueError):
                await store.prepare(war, 1, 2, 'Ulukita1', 5, CAPS, start, end)
            assert await store.snapshot(war) == pending
        with pytest.raises(ValueError):
            await store.prepare(war, 99, 2, 'Ulukita1', 5, CAPS, START)
        with pytest.raises(ValueError):
            await store.edit(war, 1, reopen=True)
    asyncio.run(scenario())


def test_title_buttons_and_restart_restore_pending_panel(tmp_path):
    async def scenario():
        bot = ui.build_bot(str(tmp_path / 'db.sqlite'))
        bot.store, war = await setup(tmp_path / 'db.sqlite')
        event = await bot.store.snapshot(war)
        embed = ui.announcement(event)
        assert '20/12/2090 22:00 (Chile)' in embed.title
        assert f'<t:{START}:F>' in embed.description
        closed = ui.WarView(bot, war, closed=True)
        assert {c.label for c in closed.children if not c.disabled} == {'Ver lista', 'Guerra finalizada'}
        await bot.store.finish(war, 1, 1)
        event = await bot.store.snapshot(war)
        embed = ui.announcement(event)
        assert '#2' in embed.title and 'Inscripciones: 0' in embed.description
        assert all(f.value == 'Sin inscritos' for f in embed.fields)
        bot.tree.sync = AsyncMock()
        bot.retry_updates.start = lambda: None
        views = []
        bot.add_view = lambda view, **kwargs: views.append((view, kwargs))
        await bot.setup_hook()
        view, kwargs = views[0]
        assert kwargs['message_id'] == 123 and view.is_persistent()
        assert [(c.label, c.custom_id, c.disabled) for c in view.children] == [('Preparar guerra', f'nw:{war}:2:prepare', False)]
        await bot.close()
    asyncio.run(scenario())


def test_reusable_wizard_edits_existing_message_and_checks_admin(tmp_path):
    async def scenario():
        bot = ui.build_bot(str(tmp_path / 'db.sqlite'))
        bot.store, war = await setup(tmp_path / 'db.sqlite')
        bot.refresh = AsyncMock(return_value=True)
        active = ui.WarView(bot, war)
        denied = interaction(admin=False)
        with pytest.raises(discord.app_commands.MissingPermissions):
            await active.finish.callback(denied)
        i = interaction()
        await active.finish.callback(i)
        confirm = i.response.send_message.call_args.kwargs['view']
        assert not (await bot.store.snapshot(war))['finished']
        with pytest.raises(discord.app_commands.MissingPermissions):
            await confirm.confirm.callback(denied)
        await confirm.confirm.callback(i)
        pending = ui.WarView(bot, war, closed=True, round_number=2, finished=True)
        with pytest.raises(discord.app_commands.MissingPermissions):
            await pending.prepare.callback(denied)
        await pending.prepare.callback(i)
        selector = i.response.send_message.call_args.kwargs['view'].children[0]
        selector._values = ['Ulukita1']
        await selector.callback(i)
        total = i.response.send_modal.call_args.args[0]
        total.total._value = '5'
        total.start._value = '20/12/2090 22:00'
        total.deadline._value = '20/12/2090 21:30'
        await total.on_submit(i)
        capacities = i.response.send_message.call_args.kwargs['view']
        await capacities.configure.callback(i)
        modal = i.response.send_modal.call_args.args[0]
        for field in modal.children:
            field._value = '1'
        await modal.on_submit(i)
        publish = i.response.send_message.call_args.kwargs['view']
        with pytest.raises(discord.app_commands.MissingPermissions):
            await publish.publish.callback(denied)
        await publish.publish.callback(i)
        await publish.publish.callback(i)
        i.channel.send.assert_not_called()
        assert bot.refresh.await_count == 2
        assert len(await bot.store.wars(include_closed=True)) == 1
        event = await bot.store.snapshot(war)
        assert event['message'] == 123 and event['round'] == 2
        assert event['starts_at'] == START and event['closes_at'] == CLOSE
        assert event['server'] == 'Ulukita1' and not event['finished']
        with pytest.raises(ValueError):
            await confirm.confirm.callback(i)
        await bot.close()
    asyncio.run(scenario())


def test_stale_edit_and_signup_forms_reject_next_round(tmp_path):
    async def scenario():
        bot = ui.build_bot(str(tmp_path / 'db.sqlite'))
        bot.store, war = await setup(tmp_path / 'db.sqlite')
        bot.refresh = AsyncMock(return_value=True)
        bot.can_call = AsyncMock(return_value=False)
        event = await bot.store.snapshot(war)
        caps = ui.EditCapsModal(bot, event)
        for field in caps.children:
            field._value = '2'
        signup = ui.SignupView(bot, 7, war, None, round_number=1)
        signup.role = 'MAIN BALL'
        await bot.store.finish(war, 1, 1)
        await bot.store.prepare(war, 1, 2, 'Ulukita1', 5, CAPS, START)
        for action in [caps.on_submit, signup.confirm.callback]:
            with pytest.raises(ValueError, match='cambió'):
                await action(interaction())
        event = await bot.store.snapshot(war)
        assert not event['signups'] and event['required'] == 5
        bot.refresh.assert_not_awaited()
        await bot.close()
    asyncio.run(scenario())


def test_migration_keeps_existing_war(tmp_path):
    path = tmp_path / 'legacy.sqlite'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE wars (id INTEGER PRIMARY KEY,guild INTEGER,channel INTEGER,message INTEGER UNIQUE,server TEXT,required INTEGER,caps TEXT,closed INTEGER DEFAULT 0,closes_at INTEGER)')
        import json
        db.execute('INSERT INTO wars VALUES (1,1,2,123,?,5,?,0,NULL)', ('Balenos1', json.dumps(CAPS)))
    async def scenario():
        store = Store(path)
        await store.init()
        await store.init()
        event = await store.snapshot(1)
        assert event['round'] == 1 and not event['finished']
        assert event['starts_at'] is None and event['message'] == 123
        await store.edit(1, 1, starts_at=START)
        assert '22:00' in ui.announcement(await store.snapshot(1)).title
    asyncio.run(scenario())
