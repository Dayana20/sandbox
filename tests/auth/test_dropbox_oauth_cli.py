from unittest.mock import Mock

import requests

from app.providers.dropbox import oauth_cli


def test_cli_connects_to_server(monkeypatch, capsys):
    start = Mock()
    start.status_code = 200
    start.json.return_value = {"transaction": "transaction", "url": "https://dropbox.test/auth"}
    finish = Mock()
    finish.status_code = 200
    finish.json.return_value = {"status": "connected", "name": "Alice"}
    post = Mock(side_effect=[start, finish])
    session = Mock()
    session.post = post
    monkeypatch.setattr(oauth_cli.requests, "Session", lambda: session)
    monkeypatch.setattr("builtins.input", lambda _: "secret-code")

    assert oauth_cli.main() == 0
    assert post.call_args_list[1].kwargs["json"] == {
        "transaction": "transaction", "code": "secret-code"
    }
    output = capsys.readouterr()
    assert "Connected as: Alice" in output.out
    assert "secret-code" not in output.out + output.err


def test_cli_unavailable_server(monkeypatch, capsys):
    session = Mock()
    session.post.side_effect = requests.ConnectionError()
    monkeypatch.setattr(oauth_cli.requests, "Session", lambda: session)
    assert oauth_cli.main() == 1
    assert "Could not start" in capsys.readouterr().err
