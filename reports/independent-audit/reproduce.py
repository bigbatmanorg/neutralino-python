"""Safe observational reproductions, not acceptance tests. Run from repository root.
All writes are to a TemporaryDirectory. No native runtime, network or real user files.
After fixes, adjust these into proper negative regression tests in the normal test suite.
"""
import asyncio
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

from neutralino import config
from neutralino.api._custom import UpdaterCustom
from neutralino.devtools import _build_target, _write_files
from neutralino.execution import ExecutionEngine
from neutralino.protocol import decode_frame
from neutralino.rpc import Registry, RpcLimits
from neutralino.types import Limits


def observe(name, fn):
    try:
        print(name, repr(fn()))
    except Exception as exc:
        print(name, 'rejected:', type(exc).__name__, str(exc))


def static_repros():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        project = root / 'project'
        project.mkdir()
        outside = root / 'outside'
        outside.write_text('original')
        try:
            (project / 'app.py').symlink_to(outside)
            (project / 'dangling').symlink_to(root / 'new-outside')
        except OSError as exc:
            print('symlink test skipped:', exc)
        else:
            observe('A06 force scaffold symlink', lambda: _write_files(project, {'app.py': 'changed'}, True))
            print('outside contents:', outside.read_text())
            observe('A06 no-force dangling symlink', lambda: _write_files(project, {'dangling': 'created'}, False))
            print('external file created:', (root / 'new-outside').exists())
            observe('A06 build target accepts external file symlink', lambda: _build_target(project / 'app.py', project, project / 'frontend', False))
    args = dict(extension_id='org.example', resources_mount=None)
    observe('A02 effective unsafe window overrides', lambda: config.build_instance_config(None, window={'tokenSecurity':'none', 'exportAuthInfo':False, 'dataLocation':'system'}, **args)['modes']['window'])
    observe('A02 null token policy', lambda: config.build_instance_config({'tokenSecurity': None}, **args)['tokenSecurity'])
    observe('A04 remote URL accepted', lambda: config.build_instance_config({'url':'https://example.test'}, **args)['url'])
    observe('A11 invalid RPC limits', lambda: RpcLimits(inbox=0, max_send_queue=0, max_active_per_peer=-1, call_timeout=float('inf')))
    observe('A11 invalid native timeout', lambda: Limits(request_timeout=float('inf')))
    observe('A16 nonfinite native JSON', lambda: decode_frame('{"event":"sample","data":NaN}'))
    r = Registry()
    r.register('f', lambda a: a, schema={'type':'object', 'properties':{'a':{'type':'integer'}}})
    m = r.discover()[0]
    try:
        m.schema['properties']['a']['type'] = 'string'
        print('A14 discovered mutation persisted:', r.discover()[0].schema)
    except Exception as exc:
        print('A14 mutation rejected:', type(exc).__name__)
    print('A17 default app IDs:', [config.build_instance_config(None, extension_id=e, resources_mount=None)['applicationId'] for e in ('org.app1','org.app2')])


class FakeHost:
    limits = Limits()
    runtime_argv = None
    app_path = '/test/app.neu'  # never accessed: fake native host records only

    def __init__(self):
        self.calls = []
        self.entered = asyncio.Event()

    async def invoke_native(self, method, data=None, **kwargs):
        self.calls.append(method)
        if method == 'app.getConfig':
            return {'applicationId':'test.app'}
        if method == 'filesystem.writeBinaryFile':
            self.entered.set()
            await asyncio.sleep(10)


async def async_repros():
    e = ExecutionEngine(1)
    gate = threading.Event()
    started = threading.Event()
    executed = []

    def first():
        started.set()
        gate.wait(2)

    t1 = asyncio.create_task(e.run_in_thread('first', first))
    await asyncio.to_thread(started.wait, 1)
    t2 = asyncio.create_task(e.run_in_thread('queued', lambda: executed.append(True)))
    await asyncio.sleep(.01)
    await e.shutdown(0)
    gate.set()
    await asyncio.wait_for(asyncio.gather(t1, t2, return_exceptions=True), 2)
    print('A13 queued work executed after shutdown:', executed)
    await e.shutdown(0)
    h = FakeHost()
    u = UpdaterCustom(h)
    with patch('neutralino.api._custom._fetch', return_value=b'{"applicationId":"test.app","version":123,"resourcesURL":true}'):
        try:
            print('A09 nonstring manifest accepted:', await u.check_for_updates('http://example.test/manifest'))
        except Exception as exc:
            print('A09 rejected:', type(exc).__name__)
    with patch('neutralino.api._custom._fetch', return_value=b'{"applicationId":"test.app","version":"1","resourcesURL":"http://example.test/bundle"}'):
        try:
            m = await u.check_for_updates('http://example.test/manifest')
        except Exception as exc:
            print('Legacy HTTP manifest rejected:', type(exc).__name__)
            return
        m['resourcesURL'] = 'http://changed.test/bundle'
        print('A09 mutation persisted:', u._manifest['resourcesURL'])
    with patch('neutralino.api._custom._fetch', return_value=b'not a valid resource bundle'):
        task = asyncio.create_task(u.install())
        try:
            await asyncio.wait_for(h.entered.wait(), 1)
        except TimeoutError:
            print('A08 write not entered')
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    print('A08 cancellation native calls:', h.calls)


if __name__ == '__main__':
    static_repros()
    asyncio.run(async_repros())
