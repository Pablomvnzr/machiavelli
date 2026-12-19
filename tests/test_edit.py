import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from machiavelli import domain
from machiavelli.domain import Store, ROLES
from machiavelli.bot import build_bot, EditCapsModal, EditDeadlineModal, EditWarView


async def prepare(path):
    store = Store(path)
    await store.init()
    war = await store.create(1, 2, 'Balenos1', 5, dict.fromkeys(ROLES, 1))
    await store.bind(war, 123)
    for user in range(1, 5):
        await store.register(1, user, f'Familia{user}')
        await store.respond(war, 1, user, 'MAIN BALL', class_name='Shai')
    return store, war


def test_edit_capacities_promotes_demotes_preserves_order_and_message(tmp_path):
    async def scenario():
        store, war = await prepare(tmp_path / 'db.sqlite')
        before = await store.snapshot(war)
        caps = dict.fromkeys(ROLES, 1)
        caps['MAIN BALL'] = 3
        await store.edit(war, 1, caps=caps)
        event = await store.snapshot(war)
        assert event['required'] == 7
        assert [r['status'] for r in event['signups']] == ['yes', 'yes', 'yes', 'waiting']
        caps['MAIN BALL'] = 1
        await store.edit(war, 1, caps=caps)
        event = await store.snapshot(war)
        assert [r['status'] for r in event['signups']] == ['yes', 'waiting', 'waiting', 'waiting']
        assert [r['seq'] for r in event['signups']] == [r['seq'] for r in before['signups']]
        assert all(r['class'] == 'Shai' for r in event['signups'])
        assert event['message'] == 123 and event['channel'] == 2
        caps['MAIN BALL'] = 0
        await store.edit(war, 1, caps=caps)
        assert all(r['status'] == 'waiting' for r in (await store.snapshot(war))['signups'])
    asyncio.run(scenario())


def test_edit_deadline_preserves_closed_state_unless_reopen(tmp_path, monkeypatch):
    async def scenario():
        clock = [1000]
        monkeypatch.setattr(domain, 'time', SimpleNamespace(time=lambda: clock[0]))
        store, war = await prepare(tmp_path / 'db.sqlite')
        await store.edit(war, 1, closes_at=1100)
        clock[0] = 1100
        # Vencida, aunque el temporizador aún no haya marcado closed=1.
        await store.edit(war, 1, closes_at=1200)
        assert (await store.snapshot(war))['closed'] == 1
        await store.edit(war, 1, closes_at=1300, reopen=True)
        event = await store.snapshot(war)
        assert event['closed'] == 0 and event['closes_at'] == 1300
        await store.edit(war, 1, closes_at=None)
        assert (await store.snapshot(war))['closes_at'] is None
        await store.close(war, 1)
        await store.edit(war, 1, caps=dict.fromkeys(ROLES, 2))
        assert (await store.snapshot(war))['closed'] == 1
        await store.edit(war, 1, closes_at=None, reopen=True)
        assert not (await store.snapshot(war))['closed']
    asyncio.run(scenario())


def test_invalid_and_cross_guild_edits_are_atomic(tmp_path, monkeypatch):
    async def scenario():
        monkeypatch.setattr(domain, 'time', SimpleNamespace(time=lambda: 1000))
        store, war = await prepare(tmp_path / 'db.sqlite')
        before = await store.snapshot(war)
        for changes in ({'caps': dict.fromkeys(ROLES, 0)}, {'caps': dict.fromkeys(ROLES, 100)},
                        {'caps': dict.fromkeys(ROLES, -1)}, {'closes_at': 999},
                        {'caps': dict.fromkeys(ROLES, 2), 'closes_at': 999}):
            with pytest.raises(ValueError):
                await store.edit(war, 1, **changes)
            assert await store.snapshot(war) == before
        with pytest.raises(ValueError):
            await store.edit(war, 99, caps=dict.fromkeys(ROLES, 2))
        draft = await store.create(1, 2, 'Balenos1', 5, dict.fromkeys(ROLES, 1))
        with pytest.raises(ValueError):
            await store.edit(draft, 1, closes_at=None)
    asyncio.run(scenario())


def test_edit_forms_permissions_and_runtime_refresh(tmp_path):
    async def scenario():
        bot = build_bot(str(tmp_path / 'db.sqlite'))
        bot.store, war = await prepare(tmp_path / 'db.sqlite')
        bot.refresh = AsyncMock(return_value=True)
        event = await bot.store.snapshot(war)
        modal = EditCapsModal(bot, event)
        assert [i.default for i in modal.children] == ['1'] * 5
        for field in modal.children:
            field._value = '2'
        interaction = SimpleNamespace(user=SimpleNamespace(id=7), guild_id=1,
                                      permissions=discord.Permissions(administrator=True),
                                      response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), send_modal=AsyncMock()),
                                      followup=SimpleNamespace(send=AsyncMock()))
        command = bot.tree.get_command('nw').get_command('editar')
        assert command.checks[0](interaction)
        await command.callback(interaction, war)
        assert isinstance(interaction.response.send_message.call_args.kwargs['view'], EditWarView)
        await modal.on_submit(interaction)
        bot.refresh.assert_awaited_once_with(war)
        assert (await bot.store.snapshot(war))['required'] == 10
        assert interaction.followup.send.call_args.kwargs['allowed_mentions'].users is False
        deadline = EditDeadlineModal(bot, event)
        deadline.deadline._value = ''
        deadline.reopen._value = 'quizás'
        with pytest.raises(ValueError):
            await deadline.on_submit(interaction)
        interaction.permissions = discord.Permissions.none()
        with pytest.raises(discord.app_commands.MissingPermissions):
            await modal.on_submit(interaction)
        assert (await bot.store.snapshot(war))['required'] == 10
        await bot.close()
    asyncio.run(scenario())


def test_independent_edits_do_not_overwrite_other_fields(tmp_path):
    async def scenario():
        store, war = await prepare(tmp_path / 'db.sqlite')
        await asyncio.gather(store.edit(war, 1, caps=dict.fromkeys(ROLES, 2)),
                             store.edit(war, 1, closes_at=9999999999))
        event = await store.snapshot(war)
        assert event['required'] == 10 and event['closes_at'] == 9999999999
    asyncio.run(scenario())
