"""Opt-in packaged EXE protocols, report reconciliation and peer sharing."""
import concurrent.futures as cf
import http.client
from http.server import ThreadingHTTPServer
import shutil
import socket
import statistics
import threading
import time
from types import SimpleNamespace

import package_validation as V
from support import HttpReader


class Origin(V.Origin):
    def do_GET(self):
        if self.path == '/chunked':
            self.send_response(200)
            self.send_header('Transfer-Encoding', 'chunked')
            self.end_headers()
            self.wfile.write(b'4\r\naaaa\r\n6\r\nbbbbbb\r\n0\r\nX-End: yes\r\n\r\n')
            return
        if self.path == '/upgrade':
            self.send_response(101)
            self.send_header('Connection', 'Upgrade')
            self.send_header('Upgrade', 'websocket')
            self.end_headers()
            self.wfile.flush()
            # Tests upgrade byte relay; no claim of a WebSocket frame/parser test.
            data = self.rfile.read(16)
            self.wfile.write(data)
            self.wfile.flush()
            self.close_connection = True
            return
        return super().do_GET()


def start(tag):
    folder = V.OUT / ('advanced_%s_%s' % (tag, time.strftime('%H%M%S')))
    folder.mkdir()
    binary = folder / 'WeakNet.exe'
    shutil.copy2(V.ROOT / 'WeakNet.exe', binary)
    p, r = V.launch(binary, folder, V.free_port(), V.free_port())
    info = V.wait_ready_file(r)
    if not info or info.get('status') != 'ready':
        V.kill_tree(p)
        raise RuntimeError(info)
    return p, info, 'http://127.0.0.1:%d' % info['ctrl_port']


def main():
    V.ARGS = SimpleNamespace(phase='advanced')
    origin = ThreadingHTTPServer(('127.0.0.1', 0), Origin)
    threading.Thread(target=origin.serve_forever, daemon=True).start()
    port = origin.server_address[1]
    procs = []
    try:
        a, ai, base = start('a')
        procs.append(a)
        b, bi, peerbase = start('b')
        procs.append(b)
        proxy = ai['proxy_port']
        # Keep-alive in the actual EXE, including a chunked response with trailers.
        c = http.client.HTTPConnection('127.0.0.1', proxy, timeout=10)
        for target, want in [('/data?n=4096', V.PAYLOAD[:4096]), ('/chunked', b'aaaabbbbbb'),
                             ('/data?n=8192', V.PAYLOAD[:8192])]:
            c.request('GET', 'http://127.0.0.1:%d%s' % (port, target))
            r = c.getresponse()
            data = r.read()
            V.rec('EXE keepalive '+target, r.status == 200 and data == want, len(data))
        c.close()
        s = socket.create_connection(('127.0.0.1', proxy), timeout=10)
        s.sendall(('GET http://127.0.0.1:%d/upgrade HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n' % (port, port)).encode())
        rd = HttpReader(s)
        status, _, _ = rd.response()
        s.sendall(b'0123456789abcdef')
        got = b''
        while len(got) < 16:
            more = s.recv(16-len(got))
            if not more:
                break
            got += more
        V.rec('EXE HTTP 101 upgrade byte relay', status == 101 and got == b'0123456789abcdef', status)
        s.close()
        # Scope must be checked against actual traffic, not merely API echo.
        V.api(base, '/api/scope', {'mode': 'only', 'list': ['weaknet-never-running.exe']})
        V.setp(base, reject_pct=100)
        before = V.api(base, '/api/status')[1]
        m = V.download(proxy, port, 65536)
        after = V.api(base, '/api/status')[1]
        V.rec('EXE non-selected process bypasses rejection', m['complete'] and
              after['stats']['bypass'] > before['stats']['bypass'], after['stats'])
        V.api(base, '/api/scope', {'mode': 'all', 'list': []})
        m = V.download(proxy, port, 1024)
        V.rec('EXE all-process scope enforces rejection', m['status'] == 502, m['status'])
        # The stopped session must freeze, even after later traffic.
        V.setp(base, down_kbps=8000)
        before = V.api(base, '/api/status')[1]
        m = V.download(proxy, port, 1024*1024)
        after = V.api(base, '/api/status')[1]
        V.api(base, '/api/run', {'enable': False})
        frozen = V.api(base, '/api/status')[1]
        V.download(proxy, port, 1024*1024)
        later = V.api(base, '/api/status')[1]
        V.RAW['report_input'] = frozen
        session = frozen.get('session') or frozen.get('test_session')
        V.rec('EXE session bytes versus receiver', m['complete'] and
              1024*1024 <= after['stats']['down']-before['stats']['down'] <= 1024*1024+1024,
              {'delta_down': after['stats']['down']-before['stats']['down'], 'body': m['bytes']})
        V.rec('EXE stop snapshot immutable', session is not None and session ==
              (later.get('session') or later.get('test_session')), session)
        import report_gen
        report = report_gen.build(frozen)
        (V.OUT / 'actual_exe_report.md').write_text(report, encoding='utf-8')
        V.rec('EXE real snapshot report generated', 'WeakNet' in report and len(report) > 1000, len(report))
        # Stop must wake an already blocked live download.
        V.setp(base, down_kbps=128)
        with cf.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(V.download, proxy, port, 2*1024*1024)
            time.sleep(1)
            start_release = time.monotonic()
            V.api(base, '/api/run', {'enable': False})
            got = future.result(timeout=10)
            elapsed = time.monotonic()-start_release
        V.rec('EXE stop releases backlog', got['complete'] and elapsed < 2, elapsed)
        uploads = []
        for _ in range(3):
            V.setp(base, up_kbps=2000)
            uploads.append(V.download(proxy, port, 1536000, upload=True))
        rate = statistics.median(1536000*8/1024/(m['duration_ms']/1000) for m in uploads)
        V.RAW['upload_rate'] = uploads
        V.rec('EXE upload rate three rounds', all(m['complete'] for m in uploads) and abs(rate/2000-1) <= .08,
              {'kbps': rate, 'deviation_pct': (rate/2000-1)*100})
        V.setp(base, down_kbps=4000)
        started = time.monotonic()
        with cf.ThreadPoolExecutor(max_workers=8) as pool:
            ms = list(pool.map(lambda _: V.download(proxy, port, 512*1024), range(8)))
        elapsed = time.monotonic()-started
        rate = sum(m['bytes'] for m in ms)*8/1024/elapsed
        V.rec('EXE eight clients share total bandwidth', all(m['complete'] for m in ms) and abs(rate/4000-1) <= .15,
              {'kbps': rate, 'seconds': elapsed, 'bytes': sum(m['bytes'] for m in ms)})
        V.setp(base, loss_pct=100, stall_ms=150)
        m = V.download(proxy, port, 2048, tunnel=True)
        V.rec('EXE loss means stall with intact payload', m['complete'] and m['duration_ms'] >= 150, m['duration_ms'])
        V.setp(base, dns_fail_pct=100)
        m = V.download(proxy, port, 2048, host='localhost')
        V.rec('EXE simulated DNS failure', m['status'] == 502, m['status'])
        V.setp(base, timeout_pct=100)
        with cf.ThreadPoolExecutor(max_workers=1) as pool:
            blocked = pool.submit(V.download, proxy, port, 2048)
            time.sleep(.5)
            still_waiting = not blocked.done()
            V.api(base, '/api/run', {'enable': False})
            released = blocked.result(timeout=10)
        V.rec('EXE blackhole pending and stop recovers', still_waiting and released['complete'])
        # Real second binary, separate on-disk stores and share listener.
        uid = V.api(base, '/api/upreset', {'name': 'LIVE-PEER', 'profile': {'down_kbps': 3456}})[1]['id']
        cid = V.api(base, '/api/combo', {'name': 'LIVE-COMBO', 'steps':
              [{'key': 'u:'+uid, 'seconds': 2}, {'key': '4g', 'seconds': 2}]})[1]['id']
        peer = V.api(peerbase, '/api/me')[1]
        pin = V.api(peerbase, '/api/share/pin')[1]['pin']
        target = {'ip': '127.0.0.1', 'share': peer['share'], 'pin': pin, 'name': peer['name']}
        code, pushed = V.api(base, '/api/push', {'peer': target, 'ids': [uid], 'combo_ids': [cid]})
        V.RAW['share_push'] = pushed
        V.rec('EXE to EXE preset and combo push', code == 200 and pushed.get('ok') and len(pushed.get('accepted', [])) == 2, pushed)
        presets = V.api(peerbase, '/api/upresets')[1]['items']
        combos = V.api(peerbase, '/api/combos')[1]['items']
        V.rec('EXE peer exposes received content', any(p['name'] == 'LIVE-PEER' and p['profile']['down_kbps'] == 3456 for p in presets)
              and any(c['name'] == 'LIVE-COMBO' for c in combos))
        _, pushed = V.api(base, '/api/push', {'peer': target, 'ids': [uid], 'combo_ids': [cid]})
        inbox = V.api(peerbase, '/api/inbox')[1]['items']
        V.rec('EXE peer duplicate conflicts reach inbox', len(pushed.get('pending', [])) == 2 and len(inbox) == 2, pushed)
        renamed = []
        for row in inbox:
            result = V.api(peerbase, '/api/inbox/resolve', {'id': row['id'], 'action': 'rename', 'name': row['name']+'-copy'})[1]
            V.rec('EXE inbox rename '+row['kind'], result.get('ok'), result)
            renamed.append((row['kind'], result.get('name')))
        stored_presets = V.api(peerbase, '/api/upresets')[1]['items']
        stored_combos = V.api(peerbase, '/api/combos')[1]['items']
        V.rec('EXE resolved inbox saved both copies', len(stored_presets) == len(presets)+1 and
              len(stored_combos) == len(combos)+1 and
              all(any(item['name'] == name for item in
                      (stored_combos if kind == 'combo' else stored_presets))
                  for kind, name in renamed) and
              not V.api(peerbase, '/api/inbox')[1]['items'],
              {'presets_before': len(presets), 'presets_after': len(stored_presets),
               'combos_before': len(combos), 'combos_after': len(stored_combos)})
        # API visibility alone does not prove disk persistence: kill the owned
        # receiving binary and reopen its same state directory before checking.
        peer_folder = V.Path(b.args[0]).parent
        V.kill_tree(b)
        procs.remove(b)
        b, ready = V.launch(peer_folder / 'WeakNet.exe', peer_folder,
                            V.free_port(), V.free_port(), 'restarted.json')
        procs.append(b)
        restarted = V.wait_ready_file(ready)
        if not restarted or restarted.get('status') != 'ready':
            raise RuntimeError(restarted)
        peerbase = 'http://127.0.0.1:%d' % restarted['ctrl_port']
        V.rec('EXE received and renamed content survives forced restart',
              V.api(peerbase, '/api/upresets')[1]['items'] == stored_presets and
              V.api(peerbase, '/api/combos')[1]['items'] == stored_combos and
              not V.api(peerbase, '/api/inbox')[1]['items'])
    except Exception:
        import traceback
        V.rec('ADVANCED exception', False, traceback.format_exc())
    finally:
        for p in reversed(procs):
            V.kill_tree(p)
        origin.shutdown()
        origin.server_close()
        V.save()
    return int(any(not r['ok'] for r in V.ROWS))


if __name__ == '__main__':
    raise SystemExit(main())
