import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from machiavelli import domain
from machiavelli.domain import parse_war_start, registration_close
from machiavelli.info_domain import ZONE
from machiavelli.bot import build_bot, TotalModal


def test_today_tomorrow_use_chile_and_cross_year():
    now=datetime(2090,12,31,22,0,tzinfo=ZONE).timestamp()
    assert parse_war_start(' HOY 23:00 ',now=now)==int(datetime(2090,12,31,23,0,tzinfo=ZONE).timestamp())
    tomorrow=int(datetime(2091,1,1,0,10,tzinfo=ZONE).timestamp())
    for text in ('Mañana 00:10','mañana 00:10','MANANA 00:10'):
        assert parse_war_start(text,now=now)==tomorrow
    assert registration_close(tomorrow)==int(datetime(2090,12,31,23,40,tzinfo=ZONE).timestamp())
    assert parse_war_start('Mañana',default_hour='00:10',now=now)==tomorrow
    assert parse_war_start('01/01/2091 00:10',now=now)==tomorrow
    with pytest.raises(ValueError,match='futuro'):
        parse_war_start('Hoy 21:00',now=now)
    with pytest.raises(ValueError,match='hora'):
        parse_war_start('Hoy',now=now)
    with pytest.raises(ValueError):
        parse_war_start('Mañana 25:00',now=now)


def test_relative_dates_keep_dst_validation():
    before=datetime(2026,9,5,20,0,tzinfo=ZONE).timestamp()
    with pytest.raises(ValueError,match='cambio de horario'):
        parse_war_start('Mañana 00:30',now=before)


def test_wizard_accepts_only_day_with_configured_hour(tmp_path,monkeypatch):
    async def scenario():
        now=datetime(2090,12,20,12,0,tzinfo=ZONE).timestamp()
        monkeypatch.setattr(domain,'time',SimpleNamespace(time=lambda:now))
        bot=build_bot(str(tmp_path/'db.sqlite')); await bot.store.init()
        await bot.store.save_info_section(1,'schedule',{'days':[1,5],'hour':'21:00'},0)
        modal=TotalModal(bot,'Balenos1')
        modal.total._value='5'; modal.start._value='Hoy'
        i=SimpleNamespace(guild_id=1,user=SimpleNamespace(id=7),permissions=SimpleNamespace(administrator=True),
                          response=SimpleNamespace(send_message=AsyncMock()))
        await modal.on_submit(i)
        view=i.response.send_message.call_args.kwargs['view']
        expected=int(datetime(2090,12,20,21,0,tzinfo=ZONE).timestamp())
        assert view.starts_at==expected and view.closes_at==expected-1800
        # Una hora explícita tiene prioridad sobre el horario habitual.
        modal.start._value='Mañana 22:00'
        await modal.on_submit(i)
        view=i.response.send_message.call_args.kwargs['view']
        assert datetime.fromtimestamp(view.starts_at,ZONE).hour==22
        await bot.close()
    asyncio.run(scenario())
