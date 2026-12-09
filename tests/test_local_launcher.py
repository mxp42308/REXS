import importlib.util
from pathlib import Path
from unittest.mock import patch

import pytest

spec=importlib.util.spec_from_file_location('local_launcher',Path(__file__).resolve().parents[1]/'scripts/run_local.py')
launcher=importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


def test_local_launcher_uses_loopback_and_reuses_key(monkeypatch):
    monkeypatch.setenv('TYPESAFE_API_KEY','fixture-key')
    with patch('uvicorn.run') as run, patch.object(launcher.getpass,'getpass') as prompt:
        launcher.main(['--prompt-key','--port','8123'])
    prompt.assert_not_called()
    run.assert_called_once_with('rexs.app:app',host='127.0.0.1',port=8123)


def test_hidden_prompt_key_is_only_in_process(monkeypatch,capsys):
    monkeypatch.delenv('TYPESAFE_API_KEY',raising=False)
    monkeypatch.setattr(launcher,'load_dotenv',lambda:None)
    monkeypatch.setattr(launcher.sys.stdin,'isatty',lambda:True)
    with patch('uvicorn.run'), patch.object(launcher.getpass,'getpass',return_value='fixture-hidden-key'):
        launcher.main(['--prompt-key'])
    assert launcher.os.environ['TYPESAFE_API_KEY']=='fixture-hidden-key'
    assert 'fixture-hidden-key' not in capsys.readouterr().out
    monkeypatch.delenv('TYPESAFE_API_KEY')


def test_load_dotenv_sets_missing_key(tmp_path,monkeypatch):
    monkeypatch.delenv('TYPESAFE_API_KEY',raising=False)
    env_file=tmp_path/'.env'
    env_file.write_text('TYPESAFE_API_KEY=from-dotenv\n',encoding='utf-8')
    launcher.load_dotenv(env_file)
    assert launcher.os.environ['TYPESAFE_API_KEY']=='from-dotenv'
    monkeypatch.delenv('TYPESAFE_API_KEY')


def test_bad_port_rejected_before_start():
    with patch('uvicorn.run') as run, pytest.raises(SystemExit): launcher.main(['--port','0'])
    run.assert_not_called()
