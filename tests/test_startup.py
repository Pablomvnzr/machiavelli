from types import SimpleNamespace
from unittest.mock import Mock

import discord
import pytest

from machiavelli import bot as ui


def test_startup_retries_transient_discord_errors(monkeypatch):
    monkeypatch.setattr(ui,'load_dotenv',lambda:None)
    monkeypatch.setenv('DISCORD_TOKEN','test-token')
    error=discord.DiscordServerError(SimpleNamespace(status=503,reason='Unavailable'),{'code':0,'message':'Unavailable'})
    run=Mock(side_effect=[error,error,None])
    monkeypatch.setattr(ui,'build_bot',lambda _:SimpleNamespace(run=run))
    sleep=Mock()
    monkeypatch.setattr(ui,'time',SimpleNamespace(sleep=sleep))
    ui.main()
    assert run.call_count==3
    assert [c.args[0] for c in sleep.call_args_list]==[5,10]


def test_invalid_token_does_not_retry(monkeypatch):
    monkeypatch.setattr(ui,'load_dotenv',lambda:None)
    monkeypatch.setenv('DISCORD_TOKEN','test-token')
    run=Mock(side_effect=discord.LoginFailure('Invalid token'))
    monkeypatch.setattr(ui,'build_bot',lambda _:SimpleNamespace(run=run))
    with pytest.raises(discord.LoginFailure):
        ui.main()
    assert run.call_count==1
