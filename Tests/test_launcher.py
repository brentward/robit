"""Run on Linux after syncing Services/Memory, using python -m unittest discover -s Tests."""
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest


@unittest.skipUnless(os.name == "posix", "Fake server uses a Unix executable script")
class Smoke(unittest.TestCase):
    def test_lifecycle(self):
        with tempfile.TemporaryDirectory(prefix="robit test ") as tmp:
            root = Path(tmp)
            cli = Path(__file__).resolve().parents[1] / "Scripts/robit.py"
            runtime = root / "RobitRuntime"
            state = runtime / "server.json"

            def run(action, success=True):
                result = subprocess.run([cli, action], env=dict(os.environ, ROBIT_HOME=tmp),
                                        capture_output=True, text=True, timeout=45)
                self.assertEqual(result.returncode == 0, success, result.stderr + result.stdout)
                return result.stdout

            fake = root / "fake-server"
            fake.write_text("""#!/usr/bin/env python3
import sys
from http.server import HTTPServer, BaseHTTPRequestHandler
if '--help' in sys.argv:
    print('--mcp-servers-config --lazy-mode --chat-template-file --load-mode --reasoning-budget --ui-config-file')
    sys.exit()
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')
HTTPServer(('127.0.0.1', int(sys.argv[sys.argv.index('--port')+1])), Handler).serve_forever()
""")
            fake.chmod(0o700)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            (root / "robit.toml").write_text(f'server="fake-server"\nmodel_dir="model files"\nport={port}\n')
            run("init")
            (root / "Context/SYSTEM.md").write_text('Test "quoted" prompt')
            (root / "Context/Qwen4-original.jinja").write_text("original")
            run("init")
            model = root / "model files"
            model.mkdir()
            (model / "mmproj-BF16.gguf").touch()
            for i in (1, 2):
                (model / f"Qwen4-35B-A3B-UD-IQ4_XS-0000{i}-of-00002.gguf").touch()
            run("doctor")
            try:
                run("start")
                first = json.loads(state.read_text())
                self.assertIn("Ready", run("status"))
                self.assertIn(json.dumps('Test "quoted" prompt')[1:-1],
                              (runtime / "Qwen4-personalized.jinja").read_text())
                run("start")
                self.assertEqual(first, json.loads(state.read_text()))
                state.write_text(json.dumps(dict(first, exe="/wrong")))
                try:
                    run("stop", False)
                finally:
                    state.write_text(json.dumps(first))
                run("restart")
                self.assertNotEqual(first["pid"], json.loads(state.read_text())["pid"])
            finally:
                run("stop")
            self.assertFalse(state.exists())
