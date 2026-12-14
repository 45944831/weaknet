"""Opt-in local binary/device validation; owned endpoints, bounded load, raw evidence.

No install, global proxy changes or commits. DeviceProbe.dex must already be pushed.
"""
import argparse
import concurrent.futures as cf
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import socketserver
import statistics
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from _t_exe_behavior import free_port, kill_tree, launch, wait_ready_file  # noqa: E402
from _device_awake import keep_awake  # noqa: E402
from live.measurement import steady_rate  # noqa: E402

ADB = os.environ.get('WEAKNET_ADB', r'C:\Program Files (x86)\Android\android-sdk\platform-tools\adb.exe')
# 真机标识只从环境变量取：仓库里不再留具体设备的序列号与内网 IP。
# 这两个值是历史审计报告 H12 点名的隐私残留，缺失时必须显式告知而不是
# 偷偷用某台设备的旧地址 —— 否则脚本会在别的机器上连一台不存在的手机。
SERIAL = os.environ.get('ANDROID_SERIAL', '')
PC = os.environ.get('WEAKNET_PC_IP', '')
OUT = ROOT / '_tmp' / 'e2e_20261210'
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
ROWS, RAW = [], {}
PAYLOAD = bytes(range(251)) * (16 * 1024 * 1024 // 251 + 1)


def save():
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / ('live_%s.json' % ARGS.phase)).write_text(json.dumps(
        {'checks': ROWS, 'raw': RAW, 'at': time.strftime('%Y-%m-%d %H:%M:%S')},
        ensure_ascii=False, indent=2), encoding='utf-8')


def rec(name, ok, detail=None):
    ROWS.append(dict(case=name, ok=bool(ok), detail=detail))
    print(('PASS ' if ok else 'FAIL ') + name + ' | ' + str(detail)[:700], flush=True)
    save()


def adb(*args, timeout=40):
    p = subprocess.run([ADB, '-s', SERIAL, *args], capture_output=True,
                       text=True, encoding='utf-8', errors='replace',
                       stdin=subprocess.DEVNULL, timeout=timeout)
    if p.returncode:
        raise RuntimeError(p.stderr.strip() or p.stdout.strip())
    return p.stdout.strip()


def api(base, path, data=None):
    req = urllib.request.Request(base + path, data=None if data is None else json.dumps(data).encode(),
                                 headers={'Content-Type': 'application/json'})
    try:
        with OPENER.open(req, timeout=12) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def setp(base, **kw):
    code, body = api(base, '/api/profile', kw)
    if code != 200:
        raise RuntimeError((code, body))
    return api(base, '/api/status')[1]


class Origin(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def do_GET(self):
        from urllib.parse import parse_qs, urlsplit
        n = int(parse_qs(urlsplit(self.path).query).get('n', ['2048'])[0])
        n = max(0, min(len(PAYLOAD), n))
        self.send_response(200)
        self.send_header('Content-Length', str(n))
        self.end_headers()
        try:
            self.wfile.write(PAYLOAD[:n])
        except (OSError, ConnectionError):
            pass

    def do_POST(self):
        n = int(self.headers.get('Content-Length', 0))
        b = self.rfile.read(n)
        reply = json.dumps({'bytes': len(b), 'sha256': hashlib.sha256(b).hexdigest()}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)


class Echo(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(20)
        try:
            while True:
                b = self.request.recv(65536)
                if not b:
                    break
                self.request.sendall(b)
        except OSError:
            pass


class UDPEcho(socketserver.BaseRequestHandler):
    def handle(self):
        data, sock = self.request
        sock.sendto(data, self.client_address)


class TCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def servers():
    result = []
    for typ, handler in [(ThreadingHTTPServer, Origin), (TCPServer, Echo),
                         (socketserver.ThreadingUDPServer, UDPEcho)]:
        srv = typ(('0.0.0.0', 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        result.append(srv)
    return result


def digest(n):
    return hashlib.sha256(PAYLOAD[:n]).hexdigest()


def download(proxy, origin, n, upload=False, tunnel=False, host='127.0.0.1'):
    start = time.monotonic()
    c = http.client.HTTPConnection('127.0.0.1', proxy, timeout=25)
    if tunnel:
        c.set_tunnel(host, origin)
    target = '/data?n=%d' % n if tunnel else 'http://%s:%d/data?n=%d' % (host, origin, n)
    try:
        c.request('POST' if upload else 'GET', target, body=PAYLOAD[:n] if upload else None,
                  headers={'Connection': 'close'})
        r = c.getresponse()
        first = time.monotonic() - start
        sha = hashlib.sha256()
        got = 0
        tl, body = [], bytearray()
        while True:
            b = r.read(8192)
            if not b:
                break
            sha.update(b)
            got += len(b)
            tl.append((time.monotonic() - start, got))
            if upload:
                body.extend(b)
        dur = time.monotonic() - start
        steady = steady_rate(tl, dur)
        received = json.loads(body) if upload and r.status == 200 else None
        return dict(status=r.status, bytes=got, sha256=sha.hexdigest(), duration_ms=dur*1000,
                    first_byte_ms=first*1000, steady_kbps=steady,
                    complete=r.status == 200 and (received == {'bytes': n, 'sha256': digest(n)}
                                                  if upload else got == n and sha.hexdigest() == digest(n)),
                    received=received, timeline=tl)
    finally:
        c.close()


def controls(base, label):
    spec = json.loads((ROOT / 'spec/spec.json').read_text(encoding='utf-8'))
    defaults = {p['key']: p['default'] for p in spec['params']}
    for path in ['/api/status', '/api/params', '/api/presets', '/api/me', '/api/share/status',
                 '/api/peers', '/api/inbox', '/api/upresets', '/api/combos', '/api/scope', '/api/targets']:
        code, value = api(base, path)
        rec(label + ' GET ' + path, code == 200, 'code=%s' % code)
        RAW[label + path] = value
    for p in spec['presets']:
        api(base, '/api/run', {'enable': True})
        code, _ = api(base, '/api/preset', {'key': p['key']})
        st = api(base, '/api/status')[1]
        want = dict(defaults, **p.get('params', {}))
        diffs = {k: [v, st['profile'].get(k)] for k, v in want.items() if st['profile'].get(k) != v}
        rec(label + ' preset ' + p['key'], code == 200 and not diffs and st['preset_key'] == p['key'], diffs)
    api(base, '/api/run', {'enable': False})
    uid = api(base, '/api/upreset', {'name': 'LIVE-20261210', 'profile': {'down_kbps': 1234}})[1]['id']
    cid = None
    try:
        api(base, '/api/preset', {'key': 'u:' + uid})
        st = api(base, '/api/status')[1]
        rec(label + ' pending selection', not st['limit_on'], st['preset_key'])
        api(base, '/api/run', {'enable': True})
        rec(label + ' user preset applies', api(base, '/api/status')[1]['profile']['down_kbps'] == 1234)
        api(base, '/api/run', {'enable': False})
        api(base, '/api/run', {'enable': True})
        rec(label + ' stop/restart restores custom', api(base, '/api/status')[1]['profile']['down_kbps'] == 1234)
        cid = api(base, '/api/combo', {'name': 'LIVE-COMBO-20261210', 'loop': True,
                  'steps': [{'key': '4g', 'seconds': 1}, {'key': 'congestion', 'seconds': 1}]})[1]['id']
        api(base, '/api/preset', {'key': 'c:' + cid})
        observed = set()
        for _ in range(14):
            st = api(base, '/api/status')[1]
            observed.add(st['profile']['down_kbps'])
            time.sleep(.25)
        rec(label + ' combo advances and loops', 20000 in observed and 512 in observed, sorted(observed))
        api(base, '/api/combo/delete', {'id': cid})
        st = api(base, '/api/status')[1]
        rec(label + ' deleting playing combo stops', st['preset_key'] == 'direct' and not st['limit_on'])
        cid = None
    finally:
        api(base, '/api/run', {'enable': False})
        if cid:
            api(base, '/api/combo/delete', {'id': cid})
        api(base, '/api/upreset/del', {'id': uid})
        setp(base)


def exe_test(origin, echo):
    isolated = OUT / ('exe_' + time.strftime('%H%M%S'))
    isolated.mkdir()
    binary = isolated / 'WeakNet.exe'
    shutil.copy2(ROOT / 'WeakNet.exe', binary)
    ctrl, proxy = free_port(), free_port()
    proc, ready = launch(binary, isolated, ctrl, proxy)
    try:
        info = wait_ready_file(ready)
        if not info or info.get('status') != 'ready':
            raise RuntimeError(info)
        ctrl, proxy = info['ctrl_port'], info['proxy_port']
        base = 'http://127.0.0.1:%s' % ctrl
        RAW['exe_ready'] = info
        controls(base, 'EXE')
        for tunnel in [False, True]:
            for up in [False, True]:
                m = download(proxy, origin, 2*1024*1024, upload=up, tunnel=tunnel)
                rec('EXE %s %s SHA256' % ('CONNECT' if tunnel else 'HTTP', 'upload' if up else 'download'), m['complete'], m)
        # Actual TCP half-close after a complete small request; server must receive EOF.
        s = socket.create_connection(('127.0.0.1', proxy), timeout=10)
        s.sendall(('CONNECT 127.0.0.1:%d HTTP/1.1\r\nHost: x\r\n\r\n' % echo).encode())
        f = s.makefile('rb')
        while f.readline() != b'\r\n':
            pass
        s.sendall(PAYLOAD[:8192])
        s.shutdown(socket.SHUT_WR)
        got = f.read()
        f.close()
        s.close()
        rec('EXE CONNECT half-close', got == PAYLOAD[:8192], len(got))
        for rate in [500, 2000, 8000]:
            samples = []
            for _ in range(3):
                setp(base, down_kbps=rate)
                m = download(proxy, origin, int(rate*128*6))
                samples.append(m)
            med = statistics.median(m['steady_kbps'] or 0 for m in samples)
            RAW['exe_rate_%s' % rate] = samples
            rec('EXE rate %s three rounds' % rate,
                all(m['complete'] and m['steady_kbps'] for m in samples) and abs(med/rate-1) <= .08,
                {'median': med, 'deviation_pct': (med/rate-1)*100})
        setp(base)
        baseline = statistics.median(download(proxy, origin, 2048)['first_byte_ms'] for _ in range(3))
        for delay in [50, 150, 300]:
            setp(base, latency_up_ms=delay, latency_down_ms=delay)
            vals = [download(proxy, origin, 2048)['first_byte_ms'] for _ in range(3)]
            delta = statistics.median(vals)-baseline
            rec('EXE latency %s+%s' % (delay, delay), abs(delta-2*delay) <= max(35, .2*2*delay), {'baseline': baseline, 'values': vals, 'delta': delta})
        setp(base, reject_pct=100)
        m = download(proxy, origin, 2048)
        rec('EXE reject', m['status'] == 502, m['status'])
        setp(base)
        stress(base, 'EXE', lambda: download(proxy, origin, 65536), ARGS.seconds)
        # Persistent settings and owned process crash/restart; never touches user processes.
        uid = api(base, '/api/upreset', {'name': 'LIVE-RESTART', 'profile': {'down_kbps': 2222}})[1]['id']
        kill_tree(proc)
        proc, ready = launch(binary, isolated, ctrl, proxy, 'restart.json')
        info = wait_ready_file(ready)
        items = api(base, '/api/upresets')[1]['items'] if info else []
        rec('EXE forced restart preserves store', any(x['id'] == uid for x in items), info)
    finally:
        kill_tree(proc)


def stress(base, label, fn, seconds):
    start = time.monotonic()
    failures, done, total = [], 0, 0
    resources = []
    next_sample = 0
    pid = RAW.get('exe_ready', {}).get('pid')
    with cf.ThreadPoolExecutor(max_workers=16) as pool:
        while time.monotonic()-start < seconds:
            results = list(pool.map(lambda _: fn(), range(32)))
            for m in results:
                done += 1
                total += m.get('bytes', 0)
                if not m.get('complete'):
                    failures.append(m)
            status = api(base, '/api/status')[1]
            if pid and time.monotonic()-start >= next_sample:
                command = 'Get-Process -Id %d | Select-Object @{n="rss";e={$_.WorkingSet64}},HandleCount,@{n="threads";e={$_.Threads.Count}} | ConvertTo-Json -Compress' % pid
                p = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', command],
                                   capture_output=True, text=True, timeout=15,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
                metrics = json.loads(p.stdout)
                metrics.update(seconds=time.monotonic()-start, stats=status.get('stats'))
                resources.append(metrics)
                next_sample += 10
            if done % 256 == 0:
                setp(base, down_kbps=8000, up_kbps=8000, latency_up_ms=10, latency_down_ms=10)
            elif done % 256 == 128:
                setp(base)
            if done % 256 == 0:
                print('%s stress %.1fs requests=%s failures=%s' % (label, time.monotonic()-start, done, len(failures)), flush=True)
    api(base, '/api/run', {'enable': False})
    rec(label+' concurrent load', not failures, dict(seconds=time.monotonic()-start,
        concurrency=16, requests=done, bytes=total, failures=failures[:20]))
    RAW[label+'_resources'] = resources
    if len(resources) >= 3:
        rss_delta = (resources[-1]['rss']-resources[1]['rss']) / 1048576
        handle_delta = resources[-1]['HandleCount']-resources[1]['HandleCount']
        rec(label+' bounded resource growth', rss_delta < 80 and handle_delta < 400,
            dict(samples=len(resources), rss_delta_mb=rss_delta, handle_delta=handle_delta,
                 thread_delta=resources[-1]['threads']-resources[1]['threads']))


def phone_probe(mode, port, n, proxy=0, count=1, workers=1):
    txt = adb('shell', 'CLASSPATH=/data/local/tmp/weaknet_validation_20261210.dex app_process /system/bin DeviceProbe %s %s %d %d %d %d %d' %
              (mode, PC, port, n, proxy, count, workers), timeout=max(90, count*35//workers))
    rows = json.loads(txt.splitlines()[-1])
    for m in rows:
        if mode == 'download':
            m['complete'] = m.get('complete') is True and m.get('sha256') == digest(n)
        if mode == 'upload':
            m['complete'] = m.get('complete') is True and m.get('received') == {'bytes': n, 'sha256': digest(n)}
    return rows


def wait_vpn(base, enable, mtu=1500):
    api(base, '/api/vpn', {'enable': enable, 'mtu': mtu} if enable else {'enable': False})
    for _ in range(60):
        st = api(base, '/api/status')[1]
        if bool(st.get('vpn_active')) == enable and (not enable or st.get('mtu_ready') and st.get('effective_mtu') == mtu):
            return st
        time.sleep(.25)
    raise RuntimeError('VPN readiness timeout: %r' % st)


def phone_test(origin, echo, udp):
    base = 'http://127.0.0.1:18899'
    before = {p: api(base, p)[1] for p in ['/api/status', '/api/scope', '/api/float']}
    RAW['phone_before'] = before
    save()
    try:
        controls(base, 'APK')
        wait_vpn(base, False)
        api(base, '/api/scope', {'mode': 'all', 'list': []})
        for proxy in [0, 8888]:
            for mode in ['download', 'upload']:
                ms = phone_probe(mode, origin, 2*1024*1024, proxy)
                rec('APK baseline %s proxy=%d' % (mode, proxy), all(m['complete'] for m in ms), ms)
        st = wait_vpn(base, True)
        RAW['vpn_on'] = st
        for mode, port, n in [('download', origin, 8*1024*1024), ('upload', origin, 2*1024*1024),
                              ('tcp', echo, 8192), ('udp', udp, 1200)]:
            ms = phone_probe(mode, port, n)
            rec('APK real IPv4 TUN '+mode, all(m['complete'] for m in ms), ms)
        for tier in [1280, 9000, 16384, 1500]:
            st = wait_vpn(base, True, tier)
            ms = phone_probe('download', origin, 1024*1024)
            rec('APK MTU %s actual transfer' % tier, st['mss'] == tier-40 and all(m['complete'] for m in ms),
                {'status_mtu': st['effective_mtu'], 'mss': st['mss'], 'transfer': ms,
                 'tun': adb('shell', 'ip addr show tun0')})
        code, _ = api(base, '/api/vpn', {'enable': True, 'mtu': 1501})
        rec('APK invalid MTU unchanged', code == 400 and api(base, '/api/status')[1]['effective_mtu'] == 1500)
        for rate in [500, 1000, 2000, 4000, 8000]:
            samples = []
            for _ in range(3):
                setp(base, down_kbps=rate)
                samples.extend(phone_probe('download', origin, int(rate*128*7)))
            med = statistics.median(m.get('steady_kbps', 0) for m in samples)
            RAW['apk_rate_%s' % rate] = samples
            rec('APK TUN rate %s three rounds' % rate,
                all(m['complete'] and m.get('steady_ms', 0) >= 2000 and m.get('steady_points', 0) >= 10 for m in samples)
                and abs(med/rate-1) <= .08, {'median': med, 'deviation_pct': (med/rate-1)*100})
        setp(base)
        baseline = statistics.median(m['first_byte_ms'] for m in phone_probe('download', origin, 2048, count=5))
        for delay in [50, 150, 300]:
            setp(base, latency_up_ms=delay, latency_down_ms=delay)
            samples = phone_probe('download', origin, 2048, count=5)
            delta = statistics.median(m['first_byte_ms'] for m in samples)-baseline
            RAW['apk_delay_%s' % delay] = samples
            rec('APK TUN delay %s+%s' % (delay, delay), all(m['complete'] for m in samples)
                and 1.5*2*delay <= delta <= 3.5*2*delay, {'baseline': baseline, 'delta': delta})
        setp(base)
        start = time.monotonic()
        batches = []
        while time.monotonic()-start < ARGS.seconds:
            batches.extend(phone_probe('download', origin, 65536, count=64, workers=8))
            print('APK stress %.1fs transfers=%d' % (time.monotonic()-start, len(batches)), flush=True)
        rec('APK TUN sustained concurrency', all(m['complete'] for m in batches),
            {'seconds': time.monotonic()-start, 'concurrency': 8, 'requests': len(batches),
             'bytes': sum(m.get('bytes', 0) for m in batches), 'failures': [m for m in batches if not m['complete']][:20]})
    finally:
        api(base, '/api/run', {'enable': False})
        wait_vpn(base, False)
        api(base, '/api/scope', before['/api/scope'])
        old = before['/api/status']
        api(base, '/api/profile', old['profile'])
        if old['preset_key'] != 'custom':
            api(base, '/api/preset', {'key': old['preset_key']})
        api(base, '/api/run', {'enable': old['limit_on']})
        if old.get('vpn_active'):
            wait_vpn(base, True, old.get('effective_mtu') or 1500)
        RAW['phone_after'] = api(base, '/api/status')[1]
        save()


def main():
    srvs = servers()
    origin, echo, udp = [s.server_address[1] for s in srvs]
    RAW['servers'] = dict(origin=origin, echo=echo, udp=udp)
    # 锁屏后 ColorOS 会冻结后台网络线程：8899 还在 LISTEN 却不回包，下载
    # 直接 Read timed out。测试期间保持常亮，退出时恢复原超时（见 _device_awake）。
    with keep_awake(ADB, SERIAL):
        try:
            if ARGS.phase in ['exe', 'all']:
                exe_test(origin, echo)
            if ARGS.phase in ['phone', 'all']:
                phone_test(origin, echo, udp)
            if ARGS.phase == 'probe':
                for mode, port, n in [('download', origin, 1024*1024), ('upload', origin, 1024*1024),
                                      ('tcp', echo, 8192), ('udp', udp, 1200)]:
                    ms = phone_probe(mode, port, n)
                    rec('Independent phone client '+mode, all(m['complete'] for m in ms), ms)
                ms = phone_probe('download', origin, 65536, count=32, workers=8)
                rec('Independent phone client concurrency', all(m['complete'] for m in ms),
                    {'count': len(ms), 'failures': [m for m in ms if not m['complete']]})
        except Exception:
            rec('HARNESS exception', False, traceback.format_exc())
        finally:
            for s in srvs:
                s.shutdown()
                s.server_close()
            save()
    print('RESULT %d/%d passed' % (sum(r['ok'] for r in ROWS), len(ROWS)), flush=True)
    return int(any(not r['ok'] for r in ROWS))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--phase', choices=['exe', 'phone', 'probe', 'all'], default='all')
    parser.add_argument('--seconds', type=int, default=180)
    ARGS = parser.parse_args()
    if ARGS.phase in ('phone', 'probe', 'all') and not (SERIAL and PC):
        parser.error("真机阶段必须设置 ANDROID_SERIAL 与 WEAKNET_PC_IP 环境变量"
                     "（仓库不再内置任何设备的序列号/内网地址）")
    raise SystemExit(main())
