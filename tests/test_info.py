import asyncio
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from machiavelli.bot import build_bot
from machiavelli.domain import Store, ROLES
from machiavelli.info_domain import next_weekly, parse_day, parse_hour, parse_session, validate_section, ZONE
from machiavelli.info import (info_embed, InfoService, InfoView, IntroModal, ScheduleView,
                             BossModal, ConflictCountModal, ConflictConfirmView)


def interaction(admin=True):
    return SimpleNamespace(guild_id=1, user=SimpleNamespace(id=7),
        permissions=discord.Permissions(administrator=admin),
        response=SimpleNamespace(send_modal=AsyncMock(), send_message=AsyncMock(),
                                 edit_message=AsyncMock(), defer=AsyncMock(), is_done=lambda: True),
        followup=SimpleNamespace(send=AsyncMock()))


def test_chile_weekly_dates_and_dst():
    assert parse_day('MIÉRCOLES') == 2
    assert parse_day('sabado') == 5
    assert parse_hour('9:05') == '09:05'
    assert parse_session('sábado 21:00') == {'day': 5, 'hour': '21:00'}
    now = datetime(2026, 12, 23, 20, 0, tzinfo=ZONE).timestamp()
    expected = datetime(2026, 12, 23, 21, 0, tzinfo=ZONE).timestamp()
    assert next_weekly(2, '21:00', now) == expected
    assert next_weekly(2, '21:00', expected) == expected+7*86400
    # Chile salta la medianoche en septiembre: la siguiente hora válida es otra semana.
    before = datetime(2026, 9, 5, 20, 0, tzinfo=ZONE).timestamp()
    stamp = next_weekly(6, '00:30', before)
    assert datetime.fromtimestamp(stamp, ZONE).strftime('%Y-%m-%d %H:%M') == '2026-09-13 00:30'
    # La hora local permanece igual, aunque cambia su desplazamiento UTC.
    before = datetime(2026, 9, 5, 22, 0, tzinfo=ZONE).timestamp()
    stamp = next_weekly(6, '21:00', before)
    assert datetime.fromtimestamp(stamp, timezone.utc).hour == 0
    for text in ('25:00', '21:90', 'mañana'):
        with pytest.raises(ValueError):
            parse_hour(text)


@pytest.mark.parametrize('section,data', [
    ('intro', ''), ('intro', 'x'*701),
    ('schedule', {'days': [], 'hour': '21:00'}),
    ('schedule', {'days': [0, 0], 'hour': '21:00'}),
    ('schedule', {'days': [7], 'hour': '21:00'}),
    ('bosses', {'sessions':[{'day':0,'hour':'21:00'}]*2,'order':['A']}),
    ('bosses', {'sessions':[{'day':0,'hour':'21:00'}],'order':['A','a']}),
    ('conflicts', [{'name':'Rival','ends_at':1}]),
])
def test_invalid_configuration(section, data):
    with pytest.raises(ValueError):
        validate_section(section, data)


def test_sections_persist_are_independent_and_reject_stale_edits(tmp_path):
    async def scenario():
        store = Store(tmp_path / 'db.sqlite')
        await store.init()
        await store.save_info_section(1, 'intro', 'Nuestro gremio', 0)
        await store.save_info_section(2, 'intro', 'Otro gremio', 0)
        await store.save_info_section(1, 'schedule', {'days':[1,5], 'hour':'21:00'}, 0)
        with pytest.raises(ValueError, match='administrador'):
            await store.save_info_section(1, 'intro', 'Borrador viejo', 0)
        restarted = Store(store.path)
        await restarted.init()
        assert (await restarted.info_section(1, 'intro'))['data'] == 'Nuestro gremio'
        assert (await restarted.info_section(2, 'intro'))['data'] == 'Otro gremio'
        await restarted.bind_info(1, 20, 30)
        assert await restarted.info_panels() == [{'guild':1,'channel':20,'message':30}]
        await restarted.save_info_section(1, 'schedule', None, 1)
        assert (await restarted.info_section(1, 'schedule'))['data'] is None
    asyncio.run(scenario())


def test_panel_aggregates_and_automatically_expires_conflicts(tmp_path):
    async def scenario():
        bot = build_bot(str(tmp_path / 'db.sqlite'))
        await bot.store.init()
        now = int(time.time())
        await bot.store.save_alliance(1, ['Auditore', 'Aliados'], 0)
        await bot.store.save_info_section(1, 'intro', 'Bienvenidos', 0)
        await bot.store.save_info_section(1, 'schedule', {'days':[2,5], 'hour':'21:00'}, 0)
        await bot.store.save_info_section(1, 'bosses', {'sessions':[{'day':4,'hour':'20:00'}], 'order':['Boss A','Boss B']}, 0)
        await bot.store.save_info_section(1, 'conflicts', [{'name':'Rival','ends_at':now+3600}], 0)
        war = await bot.store.create(1, 20, 'Balenos1', 5, dict.fromkeys(ROLES,1), starts_at=now+7200)
        await bot.store.bind(war, 99)
        other = await bot.store.create(2, 21, 'Ulukita1', 5, dict.fromkeys(ROLES,1), starts_at=now+7200)
        await bot.store.bind(other, 98)
        embed = await info_embed(bot, 1, now)
        assert embed.description == 'Bienvenidos'
        assert 'Aliados' in embed.fields[0].value
        assert 'Rival' in embed.fields[1].value
        assert 'Asedio' in embed.fields[2].value and '21:00' in embed.fields[2].value
        assert 'Balenos1' in embed.fields[3].value and 'Ulukita1' not in embed.fields[3].value
        assert '2 rondas seguidas' in embed.fields[4].value
        assert embed.fields[4].value.index('Boss A') < embed.fields[4].value.index('Boss B')
        expired = await info_embed(bot, 1, now+3601)
        assert 'Rival' not in expired.fields[1].value
        await bot.close()
    asyncio.run(scenario())


def test_admin_wizards_save_and_clear(tmp_path):
    async def scenario():
        bot = build_bot(str(tmp_path / 'db.sqlite'))
        await bot.store.init()
        i, denied = interaction(), interaction(False)
        for name in ('info','guerra','horarios','boss'):
            cmd = bot.tree.get_command(name)
            assert cmd.default_permissions.administrator
            with pytest.raises(discord.app_commands.MissingPermissions):
                cmd.checks[0](denied)
        intro = IntroModal(bot, await bot.store.info_section(1,'intro'))
        intro.intro._value = 'Nuestra hermandad'
        with pytest.raises(discord.app_commands.MissingPermissions):
            await intro.on_submit(denied)
        await intro.on_submit(i)
        view = ScheduleView(bot,7,await bot.store.info_section(1,'schedule'))
        view.days = [1,5]
        await view.hour.callback(i)
        modal = i.response.send_modal.call_args.args[0]
        modal.hour._value = '21:00'
        await modal.on_submit(i)
        assert (await bot.store.info_section(1,'schedule'))['data'] == {'days':[1,5], 'hour':'21:00'}
        boss = BossModal(bot, await bot.store.info_section(1,'bosses'))
        boss.first._value = 'viernes 21:00'
        boss.second._value = 'domingo 20:00'
        boss.order._value = 'Boss A\nBoss B'
        await boss.on_submit(i)
        assert len((await bot.store.info_section(1,'bosses'))['data']['sessions']) == 2
        # Reabrir conserva valores y la eliminación requiere confirmación.
        current = await bot.store.info_section(1,'schedule')
        view = ScheduleView(bot,7,current)
        await view.clear.callback(i)
        confirm = i.response.send_message.call_args.kwargs['view']
        assert (await bot.store.info_section(1,'schedule'))['data'] is not None
        await confirm.confirm.callback(i)
        assert (await bot.store.info_section(1,'schedule'))['data'] is None
        await bot.close()
    asyncio.run(scenario())


def test_conflict_pagination_per_enemy_duration_and_preview(tmp_path):
    async def scenario():
        bot = build_bot(str(tmp_path / 'db.sqlite'))
        await bot.store.init()
        i = interaction()
        count = ConflictCountModal(bot, await bot.store.info_section(1,'conflicts'))
        count.count._value = '6'
        await count.on_submit(i)
        view = i.response.send_message.call_args.kwargs['view']
        for start, size in ((0,5),(5,1)):
            await view.enter.callback(i)
            modal = i.response.send_modal.call_args.args[0]
            assert len(modal.children) == size
            for index, child in enumerate(modal.children,start):
                child._value = f'Rival {index} | {index+1}'
            await modal.on_submit(i)
            view = i.response.send_message.call_args.kwargs['view']
        assert isinstance(view, ConflictConfirmView)
        assert (await bot.store.info_section(1,'conflicts'))['data'] is None
        await view.confirm.callback(i)
        stored = (await bot.store.info_section(1,'conflicts'))['data']
        assert len(stored) == 6
        assert 17999 <= stored[5]['ends_at']-stored[0]['ends_at'] <= 18001
        stale = ConflictConfirmView(bot,7,{'revision':0},stored)
        with pytest.raises(ValueError, match='administrador'):
            await stale.confirm.callback(i)
        await bot.close()
    asyncio.run(scenario())


def test_publication_reuses_message_refreshes_after_restart_and_respects_permissions(tmp_path):
    async def scenario():
        bot = build_bot(str(tmp_path / 'db.sqlite'))
        await bot.store.init()
        i = interaction()
        channel = MagicMock(spec=discord.TextChannel)
        channel.id = 20
        channel.permissions_for.return_value = discord.Permissions(view_channel=True,send_messages=True,embed_links=True)
        channel.send = AsyncMock(return_value=SimpleNamespace(id=30,jump_url='https://discord.com/channels/1/20/30'))
        edit = AsyncMock()
        channel.get_partial_message.return_value = SimpleNamespace(edit=edit)
        i.channel = channel
        i.guild = SimpleNamespace(me=object())
        bot.get_channel = lambda id: channel
        view = InfoView(bot,7)
        await view.publish.callback(i)
        channel.send.assert_awaited_once()
        await view.publish.callback(i)
        channel.send.assert_awaited_once()
        edit.assert_awaited_once()
        await bot.info_service.refresh_all()
        assert edit.await_count == 1  # contenido sin cambios, sin editar otra vez
        await bot.store.save_alliance(1,['Auditore','Aliados'],0)
        await bot.info_service.refresh_all()
        assert edit.await_count == 2
        bot.info_service = InfoService(bot)
        await bot.info_service.refresh_all()
        assert edit.await_count == 3
        assert 'Aliados' in edit.call_args.kwargs['embed'].fields[0].value
        assert not edit.call_args.kwargs['allowed_mentions'].everyone
        await bot.close()
    asyncio.run(scenario())


def test_missing_info_panel_can_be_recreated_without_touching_data(tmp_path):
    async def scenario():
        bot = build_bot(str(tmp_path / 'db.sqlite'))
        await bot.store.init()
        await bot.store.bind_info(1,20,30)
        channel = MagicMock(spec=discord.TextChannel)
        channel.id=20
        channel.permissions_for.return_value=discord.Permissions(view_channel=True,send_messages=True,embed_links=True)
        missing = discord.NotFound(SimpleNamespace(status=404,reason='Not Found'), {'code':10008,'message':'Unknown Message'})
        edit=AsyncMock(side_effect=missing)
        channel.get_partial_message.return_value=SimpleNamespace(edit=edit)
        channel.send=AsyncMock(return_value=SimpleNamespace(id=31,jump_url='https://discord.com/channels/1/20/31'))
        bot.get_channel=lambda id:channel
        assert not await bot.info_service.refresh(1)
        assert not await bot.info_service.refresh(1)
        edit.assert_awaited_once()
        i=interaction(); i.channel=channel; i.guild=SimpleNamespace(me=object())
        await bot.info_service.publish(i)
        assert (await bot.info_service.panel(1))['message']==31
        assert 1 not in bot.info_service.missing
        await bot.close()
    asyncio.run(scenario())


def test_large_panel_stays_within_discord_limits(tmp_path):
    async def scenario():
        bot=build_bot(str(tmp_path/'db.sqlite'))
        await bot.store.init()
        await bot.store.save_info_section(1,'intro','*'*700,0)
        await bot.store.save_alliance(1,[str(i)+'*'*60 for i in range(20)],0)
        await bot.store.save_info_section(1,'conflicts',[{'name':str(i)+'*'*60,'ends_at':int(time.time())+3600} for i in range(20)],0)
        await bot.store.save_info_section(1,'schedule',{'days':list(range(7)),'hour':'21:00'},0)
        await bot.store.save_info_section(1,'bosses',{'sessions':[{'day':1,'hour':'20:00'},{'day':5,'hour':'21:00'}],'order':[str(i)+'*'*60 for i in range(10)]},0)
        embed=await info_embed(bot,1)
        assert len(embed)<6000
        assert all(len(field.value)<=1024 for field in embed.fields)
        for cls in (BossModal,):
            modal=cls(bot,await bot.store.info_section(1,'bosses'))
            assert len(modal.title)<=45
            assert all(len(child.label)<=45 for child in modal.children)
        await bot.close()
    asyncio.run(scenario())


def test_node_war_wizard_prefills_shared_schedule(tmp_path):
    from machiavelli.bot import CreateView
    async def scenario():
        bot = build_bot(str(tmp_path / 'db.sqlite'))
        await bot.store.init()
        await bot.store.save_info_section(1,'schedule',{'days':[1,5],'hour':'21:15'},0)
        i=interaction()
        view=CreateView(bot,7)
        selector=view.children[0]
        selector._values=['Balenos1']
        await selector.callback(i)
        modal=i.response.send_modal.call_args.args[0]
        assert modal.start.default.endswith('21:15')
        date=datetime.strptime(modal.start.default,'%d/%m/%Y %H:%M')
        assert date.weekday() in (1,5)
        assert date.replace(tzinfo=ZONE).timestamp()>time.time()
        await bot.close()
    asyncio.run(scenario())


def test_failed_panel_edit_retries_saved_configuration(tmp_path):
    async def scenario():
        bot=build_bot(str(tmp_path/'db.sqlite'))
        await bot.store.init()
        await bot.store.bind_info(1,20,30)
        error=discord.Forbidden(SimpleNamespace(status=403,reason='Forbidden'),{'code':50013,'message':'Missing Permissions'})
        edit=AsyncMock(side_effect=[error,None])
        channel=SimpleNamespace(get_partial_message=lambda id:SimpleNamespace(edit=edit))
        bot.get_channel=lambda id:channel
        await bot.store.save_info_section(1,'intro','Persistente',0)
        assert not await bot.info_service.refresh(1)
        assert (await bot.store.info_section(1,'intro'))['data']=='Persistente'
        assert await bot.info_service.refresh(1)
        assert edit.await_count==2
        await bot.close()
    asyncio.run(scenario())
