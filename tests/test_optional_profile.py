import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

from machiavelli.bot import build_bot, WarView, ProfileClasses, announcement
from machiavelli.domain import Store, ROLES


def test_members_can_join_without_profile_and_remain_in_history(tmp_path):
    async def scenario():
        bot = build_bot(str(tmp_path / 'db.sqlite'))
        await bot.store.init()
        war = await bot.store.create(1, 2, 'Balenos1', 5, dict.fromkeys(ROLES, 1))
        await bot.store.bind(war, 123)
        i = SimpleNamespace(user=SimpleNamespace(id=7), guild_id=1,
                            response=SimpleNamespace(send_message=AsyncMock()))
        await WarView(bot, war).join.callback(i)
        signup = i.response.send_message.call_args.kwargs['view']
        assert signup.main is None and signup.class_name is None
        assert await bot.store.respond(war, 1, 7, 'DEFENSA') == 'yes'
        assert await bot.store.respond(war, 1, 8, 'DEFENSA', 'Shai') == 'waiting'
        await bot.store.respond(war, 1, 9)
        await bot.store.register(2, 7, 'Bruja')
        event = await bot.store.snapshot(war)
        assert len(event['signups']) == 3
        assert event['signups'][0]['main'] is None
        assert '<@7>' in announcement(event).fields[2].value
        await bot.store.finish(war, 1, 1)
        assert (await bot.store.history(war, 1))[0]['signups'] == event['signups']
        await bot.close()
    asyncio.run(scenario())


def test_registration_only_selects_optional_class(tmp_path):
    async def scenario():
        bot = build_bot(str(tmp_path / 'db.sqlite'))
        await bot.store.init()
        i = SimpleNamespace(user=SimpleNamespace(id=7), guild_id=1,
                            response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock()))
        await bot.tree.get_command('registro').callback(i)
        view = i.response.send_message.call_args.kwargs['view']
        assert isinstance(view, ProfileClasses)
        assert 'Familia' not in view.summary()
        assert await bot.store.profile(1, 7) is None
        view.class_name = 'Shai'
        await view.save.callback(i)
        assert (await bot.store.profile(1, 7))['main'] == 'Shai'
        await bot.tree.get_command('registro').callback(i)
        view = i.response.send_message.call_args.kwargs['view']
        assert view.class_name == 'Shai'
        await view.clear.callback(i)
        assert (await bot.store.profile(1, 7))['main'] is None
        assert await bot.store.profile(2, 7) is None
        await bot.close()
    asyncio.run(scenario())


def test_existing_profiles_migrate_without_losing_classes_or_signups(tmp_path):
    path = tmp_path / 'db.sqlite'
    async def scenario():
        store = Store(path)
        await store.init()
        war = await store.create(1, 2, 'Balenos1', 5, dict.fromkeys(ROLES, 1))
        await store.respond(war, 1, 7, 'MAIN BALL')
        with sqlite3.connect(path) as db:
            db.execute('DROP TABLE profiles')
            db.execute('CREATE TABLE profiles(guild INTEGER,user INTEGER,family TEXT NOT NULL,main TEXT,PRIMARY KEY(guild,user))')
            db.executemany('INSERT INTO profiles VALUES (?,?,?,?)', [(1,7,'Old family','Shai'),(2,7,'Other family','Bruja'),(1,8,'No class',None)])
        await store.init()
        await store.init()
        assert await store.profile(1, 7) == {'guild':1, 'user':7, 'main':'Shai'}
        assert (await store.profile(2, 7))['main'] == 'Bruja'
        assert (await store.profile(1, 8))['main'] is None
        event = await store.snapshot(war)
        assert len(event['signups']) == 1 and event['signups'][0]['main'] == 'Shai'
        await store.register(1, 9, 'Musa')
        assert (await store.profile(1, 9))['main'] == 'Musa'
    asyncio.run(scenario())
