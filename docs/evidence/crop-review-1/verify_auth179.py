"""Run from lane: pinned #179 middleware against the lane's real crop routes."""
import json
import os
import subprocess
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path('repo').resolve()))
from fastapi import FastAPI
from fastapi.testclient import TestClient
from routers import post_renders as routes
from services import post_render_jobs as jobs
from tests.test_good_boy_crop import CLIENT, PAGES, CROP

source = subprocess.run(['git', '-C', 'repo', 'show', '3c73214a008f3f9007302148754c735db10447b3:services/route_auth.py'], check=True, capture_output=True, text=True).stdout
auth = types.ModuleType('_auth179')
exec(compile(source, '<pinned #179 middleware>', 'exec'), auth.__dict__)
root = Path('ext/auth-middleware-state').resolve()
store = jobs.PostRenderJobs(root)
routes.service = lambda: store
os.environ['CONTROL_PLANE_TOKEN'] = 'test-machine'
os.environ['CONTENT_LAB_CROP_IDENTITIES'] = json.dumps([{'token': 'tenant', 'client_id': CLIENT, 'page_ids': list(PAGES)}])
app = FastAPI()
app.include_router(routes.router, prefix='/api/control-plane')
app.add_middleware(auth.RouteAuthMiddleware, routes_owner=app.router)
client = TestClient(app)
url = f'/api/control-plane/v1/clients/{CLIENT}/pages/{PAGES[0]}/crop-target'
headers = {'Authorization': 'Bearer test-machine', 'X-RT-Page-Id': PAGES[0], 'X-RT-Crop-Token': 'tenant'}
for method, path in [('PUT', url), ('GET', url.replace('crop-target', 'crop-image'))]:
    route = next(r for r in auth.effective_routes(app.router) if getattr(r, 'path', '') == path.replace(CLIENT, '{client_id}').replace(PAGES[0], '{page_id}'))
    assert auth.before_body_checks(route) == [routes._crop_route_scope]
assert client.put(url, content='{bad').status_code == 401
assert client.put(url, headers={**headers, 'X-RT-Crop-Token': 'wrong'}, content='{bad').status_code == 401
assert client.put(url, headers=headers, json=CROP).status_code == 200
assert client.get(url.replace('crop-target', 'crop-image'), headers=headers).status_code == 404
print('6 checks passed: dependency discovery for both routes, anonymous malformed body, wrong identity, valid target, authenticated missing still')
