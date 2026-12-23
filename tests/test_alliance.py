import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from machiavelli.bot import build_bot, AllyCountModal, AllyManageView
from machiavelli.domain import Store


def interaction(admin=True):
    return SimpleNamespace(user=SimpleNamespace(id=7), guild_id=1,
        permissions=discord.Permissions(administrator=admin),
        response=SimpleNamespace(send_modal=AsyncMock(), send_message=AsyncMock(),
                                 edit_message=AsyncMock(), is_done=lambda: False),
        followup=SimpleNamespace(send=AsyncMock()))


def test_alliance_persists_isolates_and_rejects_stale_changes(tmp_path):
    async def scenario():
        store = Store(tmp_path / 'db.sqlite')
        await store.init()
        assert await store.alliance(1) == {'names': [], 'revision': 0}
        await store.save_alliance(1, [' Auditore ', 'Aliados'], 0)
        await store.save_alliance(2, ['Otro', 'Segundo'], 0)
        restarted = Store(store.path)
        await restarted.init()
        assert (await restarted.alliance(1))['names'] == ['Auditore', 'Aliados']
        with pytest.raises(ValueError, match='administrador'):
            await store.save_alliance(1, ['Viejo', 'Borrador'], 0)
        await store.save_alliance(1, [], 1, dissolve=True)
        assert await store.alliance(1) == {'names': [], 'revision': 2}
        assert (await store.alliance(2))['names'] == ['Otro', 'Segundo']
        with pytest.raises(ValueError):
            await store.save_alliance(1, ['Viejo', 'Borrador'], 0)
    asyncio.run(scenario())


@pytest.mark.parametrize('names', [[], ['Solo'], ['A', ' a '], ['', 'B'], ['A\nB', 'C'], ['A'*65, 'B'], [str(n) for n in range(21)]])
def test_invalid_alliance_does_not_save(tmp_path, names):
    async def scenario():
        store = Store(tmp_path / 'db.sqlite')
        await store.init()
        with pytest.raises(ValueError):
            await store.save_alliance(1, names, 0)
        assert (await store.alliance(1))['revision'] == 0
    asyncio.run(scenario())


def test_wizard_multiple_pages_preview_permissions_and_dissolution(tmp_path):
    async def scenario():
        bot = build_bot(str(tmp_path / 'db.sqlite'))
        await bot.store.init()
        cmd = bot.tree.get_command('ally')
        assert cmd.default_permissions.administrator
        denied = interaction(False)
        with pytest.raises(discord.app_commands.MissingPermissions):
            cmd.checks[0](denied)
        i = interaction()
        await cmd.callback(i)
        count = i.response.send_modal.call_args.args[0]
        assert isinstance(count, AllyCountModal)
        count.count._value = '7'
        with pytest.raises(discord.app_commands.MissingPermissions):
            await count.on_submit(denied)
        await count.on_submit(i)
        view = i.response.send_message.call_args.kwargs['view']
        assert not await view.interaction_check(denied)
        for start, size in ((0, 5), (5, 2)):
            await view.names_button.callback(i)
            modal = i.response.send_modal.call_args.args[0]
            assert len(modal.children) == size
            for index, field in enumerate(modal.children, start):
                field._value = f'Gremio {index+1}'
            await modal.on_submit(i)
            view = i.response.send_message.call_args.kwargs['view']
        assert (await bot.store.alliance(1))['names'] == []
        assert 'tu gremio' in i.response.send_message.call_args.args[0]
        with pytest.raises(discord.app_commands.MissingPermissions):
            await view.confirm.callback(denied)
        await view.confirm.callback(i)
        await view.confirm.callback(i)
        saved = await bot.store.alliance(1)
        assert len(saved['names']) == 7 and saved['revision'] == 1
        await cmd.callback(i)
        manage = i.response.send_message.call_args.kwargs['view']
        assert isinstance(manage, AllyManageView)
        await manage.edit.callback(i)
        edit = i.response.send_modal.call_args.args[0]
        assert edit.count.default == '7'
        await manage.dissolve.callback(i)
        confirm = i.response.send_message.call_args.kwargs['view']
        await confirm.cancel.callback(i)
        assert await bot.store.alliance(1) == saved
        await manage.dissolve.callback(i)
        await i.response.send_message.call_args.kwargs['view'].confirm.callback(i)
        assert (await bot.store.alliance(1))['names'] == []
        await bot.close()
    asyncio.run(scenario())
