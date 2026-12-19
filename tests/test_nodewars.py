import asyncio

import pytest

from machiavelli.domain import Store, ROLES, SERVERS, validate
from machiavelli.bot import build_bot, announcement, WarView, CapacityModal, SignupView, ProfileClasses


def run(coro):
    return asyncio.run(coro)


async def setup(path, caps=None):
    store = Store(path)
    await store.init()
    caps = caps or dict(zip(ROLES, (1, 2, 1, 0, 0)))
    war = await store.create(1, 2, 'Ulukita1', sum(caps.values()), caps)
    for user in range(1, 12):
        await store.register(1, user, f'Familia{user}')
    return store, war


def test_tiers_and_validation():
    assert SERVERS['Serendia1'] == 'T1'
    assert SERVERS['Ulukita1'] == 'T3'
    with pytest.raises(ValueError):
        validate('Balenos1', 10, dict.fromkeys(ROLES, 1))
    with pytest.raises(ValueError):
        validate('Fake', 5, dict.fromkeys(ROLES, 1))


def test_registration(tmp_path):
    async def scenario():
        store, war = await setup(tmp_path / 'db.sqlite')
        with pytest.raises(ValueError):
            await store.register(1, 50, '   ')
        with pytest.raises(ValueError):
            await store.respond(war, 1, 50, 'DEFENSA')
        await store.register(1, 50, ' MiFamilia ', 'Shai')
        assert (await store.profile(1, 50))['family'] == 'MiFamilia'
        assert await store.profile(2, 50) is None
        await store.register(1, 50, 'Nueva', None)
        assert (await store.profile(1, 50))['main'] is None
    run(scenario())


def test_waitlist_fifo_idempotency_and_change(tmp_path):
    async def scenario():
        store, war = await setup(tmp_path / 'db.sqlite')
        assert await store.respond(war, 1, 1, 'DEFENSA') == 'yes'
        assert await store.respond(war, 1, 2, 'DEFENSA') == 'waiting'
        assert await store.respond(war, 1, 3, 'DEFENSA') == 'waiting'
        assert await store.respond(war, 1, 2, 'DEFENSA', 'Shai') == 'waiting'
        await store.respond(war, 1, 1)
        event = await store.snapshot(war)
        rows = {r['user']: r for r in event['signups']}
        assert rows[1]['status'] == 'no'
        assert rows[2]['status'] == 'yes'
        assert rows[2]['class'] == 'Shai'
        assert rows[3]['status'] == 'waiting'
        await store.respond(war, 1, 2, 'MAIN BALL')
        rows = {r['user']: r for r in (await store.snapshot(war))['signups']}
        assert rows[3]['status'] == 'yes'
        assert rows[2]['status'] == 'yes'
        assert len(rows) == 3
        assert await store.respond(war, 1, 4, 'BANDERA') == 'waiting'
    run(scenario())


def test_permissions_close_and_persistence(tmp_path):
    async def scenario():
        path = tmp_path / 'db.sqlite'
        store, war = await setup(path)
        with pytest.raises(ValueError):
            await store.respond(war, 1, 1, 'CALLER')
        with pytest.raises(ValueError):
            await store.respond(war, 2, 1, 'MAIN BALL')
        assert await store.respond(war, 1, 1, 'CALLER', caller=True) == 'yes'
        assert await store.respond(war, 1, 2, 'CALLER', caller=True) == 'waiting'
        await store.bind(war, 123)
        reopened = Store(path)
        await reopened.init()
        assert len(await reopened.wars()) == 1
        assert len((await reopened.snapshot(war))['signups']) == 2
        await reopened.close(war, 1)
        with pytest.raises(ValueError):
            await reopened.respond(war, 1, 3, 'MAIN BALL')
    run(scenario())


def test_concurrent_last_seat(tmp_path):
    async def scenario():
        store, war = await setup(tmp_path / 'db.sqlite')
        results = await asyncio.gather(*(store.respond(war, 1, u, 'DEFENSA') for u in range(1, 12)))
        assert results.count('yes') == 1
        assert results.count('waiting') == 10
        rows = (await store.snapshot(war))['signups']
        assert len(rows) == 11
    run(scenario())


def test_discord_components_and_embed(tmp_path):
    async def scenario():
        bot = build_bot(str(tmp_path / 'bot.sqlite'))
        view = WarView(bot, 5)
        assert view.is_persistent()
        assert len({c.custom_id for c in view.children}) == 6
        assert len(CapacityModal(bot, 'Balenos1', 30).children) == 5
        signup = SignupView(bot, 1, 5, None)
        assert all(len(c.options) <= 25 for c in signup.children if hasattr(c, 'options'))
        profile = ProfileClasses(bot, 1, 'Familia', None)
        assert len(profile.children) == 4
        commands = {c.name: c for c in bot.tree.get_commands()}
        assert set(commands) == {'registro', 'nw', 'm'}
        assert commands['nw'].default_permissions.administrator
        event = {'id': 1, 'server': 'Ulukita1', 'required': 200,
                 'caps': dict.fromkeys(ROLES, 40), 'closed': False,
                 'signups': [{'user': u, 'role': ROLES[u % 5], 'family': 'F' * 32,
                              'class': 'Dark Knight', 'main': None, 'status': 'yes'} for u in range(200)]}
        embed = announcement(event)
        assert len(embed) < 6000
        assert all(len(field.value) <= 1024 for field in embed.fields)
        assert '200/200' in embed.description
        await bot.close()
    run(scenario())


def test_wizard_publish_and_signup_callbacks(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import machiavelli.bot as ui

    def interaction():
        response = SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(),
                                   defer=AsyncMock(), is_done=lambda: True)
        return SimpleNamespace(user=SimpleNamespace(id=7), guild_id=1, channel_id=2,
                               response=response, followup=SimpleNamespace(send=AsyncMock()),
                               channel=SimpleNamespace(id=2, send=AsyncMock(return_value=SimpleNamespace(id=99, jump_url='https://discord.com/channels/1/2/99'))),
                               edit_original_response=AsyncMock())

    async def scenario():
        monkeypatch.setattr(ui, 'is_admin', lambda i: True)
        bot = build_bot(str(tmp_path / 'flow.sqlite'))
        await bot.store.init()
        total = ui.TotalModal(bot, 'Ulukita1')
        total.total._value = '5'
        total.start._value = '20/12/2090 22:00'
        step1 = interaction()
        await total.on_submit(step1)
        assert isinstance(step1.response.send_message.call_args.kwargs['view'], ui.CapacityView)
        caps = ui.CapacityModal(bot, 'Ulukita1', 5, starts_at=ui.parse_deadline('20/12/2090 22:00'))
        for child in caps.children:
            child._value = '1'
        step2 = interaction()
        await caps.on_submit(step2)
        publish = step2.response.send_message.call_args.kwargs['view']
        step3 = interaction()
        await publish.publish.callback(step3)
        await publish.publish.callback(step3)
        step3.channel.send.assert_awaited_once()
        assert (await bot.store.wars())[0]['message'] == 99
        await bot.store.register(1, 7, 'Auditore')
        bot.refresh = AsyncMock(return_value=True)
        signup = ui.SignupView(bot, 7, 1, None)
        signup.role = 'MAIN BALL'
        signup.class_name = 'Shai'
        await signup.confirm.callback(interaction())
        assert (await bot.store.snapshot(1))['signups'][0]['status'] == 'yes'
        profile = ui.ProfileClasses(bot, 7, 'Auditore', 'Shai')
        await profile.clear.callback(interaction())
        assert (await bot.store.profile(1, 7))['main'] is None
        view = ui.WarView(bot, 1)
        step4 = interaction()
        await view.change_class.callback(step4)
        edit_view = step4.response.send_message.call_args.kwargs['view']
        assert edit_view.role == 'MAIN BALL'
        assert edit_view.class_name == 'Shai'
        await bot.close()
    run(scenario())
