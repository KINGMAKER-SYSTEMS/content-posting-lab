"""All job sockets authenticate before accepting or starting work."""

from urllib.parse import urlencode

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from routers import captions, clipper, recreate


@pytest.fixture(params=[captions, clipper, recreate], ids=['captions', 'clipper', 'recreate'])
def socket_client(request, monkeypatch, tmp_path):
    module = request.param
    monkeypatch.setattr(recreate, '_safe_recreate_job_dir', lambda *args: tmp_path)

    async def forbidden_pipeline(*args, **kwargs):
        pytest.fail('authentication tests must not start work')

    monkeypatch.setattr(module, '_run_pipeline', forbidden_pipeline)
    app = FastAPI()
    app.include_router(module.router, prefix='/api/jobs')
    with TestClient(app) as client:
        yield client
    assert not module._ws_clients.get('auth-test')


@pytest.mark.parametrize('credential', [
    {},
    {'headers': {'x-api-key': 'wrong'}},
    {'headers': {'Authorization': 'Bearer wrong'}},
    {'query': 'wrong'},
    {'query': 'invalid-秘密'},
])
def test_refuses_invalid_credentials(socket_client, monkeypatch, credential):
    monkeypatch.setenv('APP_API_KEY', 'secret')
    url = '/api/jobs/ws/auth-test'
    if 'query' in credential:
        url += '?' + urlencode({'api_key': credential['query']})
    with pytest.raises(WebSocketDisconnect) as exc:
        with socket_client.websocket_connect(url, headers=credential.get('headers', {})):
            pytest.fail('unauthorized socket accepted')
    assert exc.value.code == 1008


@pytest.mark.parametrize('credential', ['header', 'bearer', 'query', 'unset', 'blank'])
def test_authorized_socket_gets_pong(socket_client, monkeypatch, credential):
    key = 'secret+&=?/秘密'
    monkeypatch.setenv('APP_API_KEY', key)
    headers = {}
    url = '/api/jobs/ws/auth-test'
    if credential in {'header', 'bearer'}:
        key = 'secret'
        monkeypatch.setenv('APP_API_KEY', key)
        headers = {'x-api-key': key} if credential == 'header' else {'Authorization': f'Bearer {key}'}
    elif credential == 'query':
        url += '?' + urlencode({'api_key': key})
    elif credential == 'unset':
        monkeypatch.delenv('APP_API_KEY')
    else:
        monkeypatch.setenv('APP_API_KEY', '')
    with socket_client.websocket_connect(url, headers=headers) as ws:
        ws.send_json({'action': 'ping'})
        assert ws.receive_json() == {'event': 'pong'}
