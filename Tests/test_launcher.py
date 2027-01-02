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
    print('--batch-size --ubatch-size --fit')
    print('--cpu-mask --cpu-mask-batch --cpu-strict --cpu-strict-batch')
    sys.exit()
import json
with open("test-args.json", "w") as f:
    json.dump(sys.argv, f)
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
                argv = runtime / "test-args.json"
                self.assertNotIn("--cpu-mask", json.loads(argv.read_text()))
                def memory_args():
                    return json.loads((runtime / "mcp.json").read_text())["mcpServers"]["memory"]["args"]
                self.assertEqual(memory_args()[1:], ["--root", str((root / "Memories").resolve())])
                first = json.loads(state.read_text())
                state.unlink()
                self.assertIn("Recovered server tracking", run("status"))
                self.assertEqual(first, json.loads(state.read_text()))
                state.write_text(json.dumps(dict(first, created=0)))
                self.assertIn("Recovered server tracking", run("status"))
                self.assertEqual(first, json.loads(state.read_text()))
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
                config = root / "robit.toml"
                base = config.read_text()
                shared = root / "Shared Notes"
                base += 'memories="Shared Notes"\n'
                config.write_text(base)
                run("doctor", False)
                self.assertFalse(shared.exists())
                shared.mkdir()
                for invalid in ('batch_size=0', 'ubatch_size=true', 'fit="off"',
                                'batch_size=512\nubatch_size=1024', 'cpu_mask=555', 'cpu_mask="0"', 'cpu_mask_batch="zz"',
                                'cpu_strict="false"', 'cpu_strict_batch=1'):
                    config.write_text(base + invalid)
                    run("doctor", False)
                config.write_text(base + 'batch_size=4096\nubatch_size=4096\nfit=false\n'
                                  'cpu_moe=19\ncpu_mask="555"\ncpu_mask_batch="ff555"\n'
                                  'cpu_strict=true\ncpu_strict_batch=true\n')
                self.assertIn("CPU affinity:", run("doctor"))
                run("restart")
                self.assertEqual(memory_args()[1:], ["--root", str(shared.resolve()),
                                                     "--require-existing-root"])
                actual = json.loads(argv.read_text())
                for flag, value in [("--batch-size", "4096"), ("--ubatch-size", "4096"),
                                    ("--fit", "off"), ("--n-cpu-moe", "19"), ("--cpu-mask", "555"),
                                    ("--cpu-mask-batch", "ff555"), ("--cpu-strict", "1"),
                                    ("--cpu-strict-batch", "1")]:
                    self.assertEqual(actual[actual.index(flag) + 1], value)
                self.assertNotEqual(first["pid"], json.loads(state.read_text())["pid"])
            finally:
                run("stop")
            self.assertFalse(state.exists())
            with socket.socket() as unrelated:
                unrelated.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                unrelated.bind(("127.0.0.1", port))
                unrelated.listen()
                run("stop", False)
                self.assertFalse(state.exists())
