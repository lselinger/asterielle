# SPDX-License-Identifier: GPL-3.0-or-later
"""Serve only the offline SMART modules and test data to a temporary local browser."""
import hashlib
import html
import json
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread

root = Path(__file__).resolve().parent.parent
files = ['observing-time.js', 'observing-time-data.js', 'acquisition-budget.js', 'smart-intervals.js', 'smart-optimize.js', 'planner-model.js', 'browser-id.js',
         'night-programme.js', 'sky-dome.js', 'celestial-trajectory.js', 'night-timeline.js', 'target-pictures.js',
         'picture-studio.js', 'smart-worker.js', 'planner-window.js', 'framing-state.js',
         'guided-workflows.js', 'observatory-preferences.js']


def main():
    browser = shutil.which('google-chrome') or shutil.which('chromium')
    assets = {'/'+f: (root/'web'/f).read_bytes() for f in files}
    assets['/checks.js'] = (root/'tests/test_smart.js').read_bytes()
    assets['/programme-checks.js'] = (root/'tests/test_night_programme.js').read_bytes()
    assets['/framing-checks.js'] = (root/'tests/test_framing_state.js').read_bytes()
    sky = Path(sys.argv[1]).read_bytes() if len(sys.argv)>1 else b'[]'
    assets['/sky.js'] = b'export default '+sky+b';'
    done = Event()
    assets['/'] = b'''<!DOCTYPE html><title>SMART offline</title><pre>waiting</pre>
<img src="/hold" alt="" hidden>
<script>onerror=(message,source,line)=>{document.querySelector('pre').textContent=JSON.stringify({error:[message,source,line].join(' ')})}</script><script type="module">
import {run, checkVisibilityRetry, checkWorker} from '/checks.js';
import {testNightProgramme,programmeWorkload} from '/programme-checks.js';
import {checkFramingPresentation} from '/framing-checks.js';
try {

 const result=run();
 result.programme=testNightProgramme();
 result.programme_workload=programmeWorkload();
 result.framing_presentation=checkFramingPresentation();
 result.worker=await checkWorker(result.timings);
 result.visibility_retry=await checkVisibilityRetry();
 document.querySelector('pre').textContent=JSON.stringify(result);
} catch(e) { document.querySelector('pre').textContent=JSON.stringify({error:e.stack||String(e)}); }
finally { fetch('/finished'); }
</script>'''

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path in ('/hold', '/finished'):
                if self.path == '/hold':
                    done.wait(30)
                else:
                    done.set()
                self.send_response(204)
                self.end_headers()
                return
            if self.path not in assets:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'text/html' if self.path=='/' else 'text/javascript')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(assets[self.path])

        def log_message(self, *args):
            pass

    with tempfile.TemporaryDirectory(prefix='smart-offline-') as folder, ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            proc = subprocess.run([browser, '--headless', '--disable-gpu', '--disable-background-networking',
                                   '--no-first-run', '--no-default-browser-check', '--disable-sync',
                                   '--user-data-dir='+folder, '--dump-dom', 'http://127.0.0.1:%d/' % server.server_port],
                                  timeout=120, capture_output=True, text=True)
        finally:
            server.shutdown()
        match = re.search(r'<pre>(.*?)</pre>',proc.stdout,re.S)
        if not match or match[1]=='waiting':
            sys.exit(proc.stderr[-1600:]+'\n'+proc.stdout[:400])
        result=json.loads(html.unescape(match[1]))
        if 'error' in result:
            sys.exit(result['error'])
        result.update(machine=platform.machine(),browser=subprocess.check_output([browser,'--version'],text=True).strip(),
                      sky_sha256=hashlib.sha256(sky).hexdigest(),
                      modules={f:hashlib.sha256(assets['/'+f]).hexdigest() for f in files})
        json.dump(result,sys.stdout,indent=2)
        print()


if __name__ == '__main__':
    main()
