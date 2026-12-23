import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from machiavelli.domain import Store, ROLES
from machiavelli.bot import build_bot, SetupView, PublishView, announcement_channel, is_caller


def run(coro):
    return asyncio.run(coro)


def channel(channel_id=20, allowed=True):
    result = MagicMock(spec=discord.TextChannel)
    result.id = channel_id
    result.permissions_for.return_value = SimpleNamespace(
        view_channel=allowed, send_messages=allowed, embed_links=allowed, attach_files=allowed)
    result.send = AsyncMock(return_value=SimpleNamespace(id=99, jump_url='https://discord.com/channels/1/20/99'))
    return result


def interaction(target, admin=True):
    user = MagicMock(spec=discord.Member)
    user.id = 7
    user.guild_permissions = SimpleNamespace(administrator=admin)
    role = SimpleNamespace(id=30, managed=False, is_default=lambda: False)
    guild = SimpleNamespace(me=object(), get_channel=lambda id: target if id == target.id else None,
                            get_role=lambda id: role if id == role.id else None)
    return SimpleNamespace(user=user, permissions=discord.Permissions(administrator=admin), guild=guild, guild_id=1, channel_id=2, channel=SimpleNamespace(id=2, send=AsyncMock()),
                           response=SimpleNamespace(edit_message=AsyncMock(), defer=AsyncMock(), send_message=AsyncMock(), is_done=lambda: True),
                           followup=SimpleNamespace(send=AsyncMock()), edit_original_response=AsyncMock())


def test_settings_persist_and_isolate(tmp_path):
    async def scenario():
        store = Store(tmp_path / 'db.sqlite')
        await store.init()
        assert await store.settings(1) is None
        await store.register(1, 10, 'Shai')
        await store.configure(1, 20, 30)
        await store.configure(2, 21, 31)
        await store.configure(1, 22, 32)
        restarted = Store(store.path)
        await restarted.init()
        assert (await restarted.settings(1))['channel'] == 22
        assert (await restarted.settings(2))['caller_role'] == 31
        assert (await restarted.profile(1, 10))['main'] == 'Shai'
    run(scenario())


def test_caller_uses_role_id_and_legacy_fallback(tmp_path):
    async def scenario():
        bot = build_bot(str(tmp_path / 'db.sqlite'))
        await bot.store.init()
        member = MagicMock(spec=discord.Member)
        member.roles = [SimpleNamespace(id=30, name='Líder de combate')]
        event = SimpleNamespace(user=member, guild_id=1)
        assert not await bot.can_call(event)
        await bot.store.configure(1, 20, 30)
        assert await bot.can_call(event)
        event.guild_id = 2
        assert not await bot.can_call(event)
        member.roles = [SimpleNamespace(id=999, name='CALLER')]
        assert await bot.can_call(event)
        event.guild_id = 1
        assert not await bot.can_call(event)
        await bot.close()
    run(scenario())


def test_setup_save_permission_and_invalid_targets(tmp_path):
    async def scenario():
        bot = build_bot(str(tmp_path / 'db.sqlite'))
        await bot.store.init()
        view = SetupView(bot, 7)
        view.channel_id, view.role_id = 20, 30
        denied = interaction(channel(), admin=False)
        assert not await view.interaction_check(denied)
        with pytest.raises(ValueError):
            await view.save.callback(denied)
        assert await bot.store.settings(1) is None
        forbidden = interaction(channel(allowed=False))
        with pytest.raises(ValueError):
            await view.save.callback(forbidden)
        assert await bot.store.settings(1) is None
        valid = interaction(channel())
        await view.save.callback(valid)
        assert (await bot.store.settings(1))['caller_role'] == 30
        view.role_id = 99
        with pytest.raises(ValueError):
            await view.save.callback(valid)
        view.channel_id = 99
        with pytest.raises(ValueError):
            await view.save.callback(valid)
        assert (await bot.store.settings(1))['channel'] == 20
        setup = bot.tree.get_command('m').get_command('setup')
        assert setup.checks
        assert bot.tree.get_command('m').default_permissions.administrator
        await bot.close()
    run(scenario())


def test_publish_routes_only_new_wars(tmp_path):
    async def scenario():
        bot = build_bot(str(tmp_path / 'db.sqlite'))
        await bot.store.init()
        caps = dict.fromkeys(ROLES, 1)
        old = await bot.store.create(1, 2, 'Balenos1', 5, caps)
        await bot.store.configure(1, 20, 30)
        target = channel()
        event = interaction(target)
        publish = PublishView(bot, 7, 'Ulukita1', 5, caps, starts_at=9999999999)
        await publish.publish.callback(event)
        target.send.assert_awaited_once()
        event.channel.send.assert_not_awaited()
        assert (await bot.store.snapshot(old))['channel'] == 2
        assert (await bot.store.wars())[0]['channel'] == 20
        await bot.close()
    run(scenario())


def test_global_command_sync_and_legacy_cleanup(tmp_path, monkeypatch):
    async def scenario():
        monkeypatch.setenv('DISCORD_GUILD_ID', '123')
        bot = build_bot(str(tmp_path / 'db.sqlite'))
        bot.tree.sync = AsyncMock()
        bot.retry_updates.start = MagicMock()
        await bot.setup_hook()
        assert bot.tree.sync.call_count == 2
        assert bot.tree.sync.call_args_list[0].kwargs == {}
        assert bot.tree.sync.call_args_list[1].kwargs['guild'].id == 123
        assert bot.tree.get_commands(guild=discord.Object(id=123)) == []
        assert {c.name for c in bot.tree.get_commands()} == {'registro', 'nw', 'm', 'ally', 'info', 'horarios', 'boss', 'guerra', 'rolnode', 'ayuda', 'ausencia', 'ausencias'}
        await bot.close()
    run(scenario())


@pytest.mark.parametrize('role_name', ['Mentore', 'Admin', 'Oficial', 'Cualquier nombre'])
def test_admin_role_name_does_not_matter(tmp_path, role_name):
    from machiavelli.bot import is_admin, require_admin
    from discord import app_commands

    async def scenario():
        bot = build_bot(str(tmp_path / 'permissions.sqlite'))
        event = interaction(channel())
        event.user.roles = [SimpleNamespace(name=role_name)]
        assert is_admin(event)
        assert require_admin(event)
        view = SetupView(bot, event.user.id)
        assert await view.interaction_check(event)
        for group, command in [('m', 'setup'), ('nw', 'crear'), ('nw', 'cerrar')]:
            check = bot.tree.get_command(group).get_command(command).checks[0]
            assert check(event)
            event.permissions = discord.Permissions.none()
            with pytest.raises(app_commands.MissingPermissions):
                check(event)
            assert not is_admin(event)
            event.permissions = discord.Permissions(administrator=True)
        event.guild_id = None
        assert not is_admin(event)
        await bot.close()
    run(scenario())


def test_commands_are_guild_installed_and_setup_lists_text_channels(tmp_path):
    async def scenario():
        bot = build_bot(str(tmp_path / 'contexts.sqlite'))
        for command in bot.tree.get_commands():
            payload = command.to_dict(bot.tree)
            assert payload['integration_types'] == [0]
            assert payload['contexts'] == [0]
        await bot.store.init()
        event = interaction(channel())
        setup = bot.tree.get_command('m').get_command('setup')
        await setup.callback(event)
        sent = event.response.send_message.call_args
        assert sent.kwargs['ephemeral'] is True
        view = sent.kwargs['view']
        selectors = [item for item in view.children if isinstance(item, discord.ui.ChannelSelect)]
        assert len(selectors) == 1
        assert selectors[0].channel_types == [discord.ChannelType.text]
        assert '¿En qué canal' in sent.args[0]
        await bot.close()
    run(scenario())
