import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer


class BenchmarkTest(unittest.TestCase):
    def test_manual_server(self):
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def respond(self, data):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())

            def do_GET(self):
                self.respond({"status": "ok", "chat_template": "PRIVATE_TEMPLATE"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/tokenize":
                    return self.respond({"tokens": list(body["content"].encode())})
                calls.append(body)
                n = body["n_predict"]
                time.sleep(.32)
                self.respond({"content": "PRIVATE_RESULT", "timings": {
                    "predicted_n": n if n != 99 else 35, "prompt_n": (
                        len(body["prompt"]) if isinstance(body["prompt"], list) else 1200),
                    "prompt_per_second": 450, "predicted_per_second": 50 + len(calls)}})

        with HTTPServer(("127.0.0.1", 0), Handler) as server, tempfile.TemporaryDirectory() as tmp:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            env = dict(os.environ, ROBIT_HOME=tmp)
            if os.name == "posix":
                fake = Path(tmp) / "nvidia-smi"
                fake.write_text("#!/bin/sh\necho '0, 50, 15000, 1011, 115, 50, 1800'\n")
                fake.chmod(0o700)
                env["PATH"] = tmp + os.pathsep + env["PATH"]
            cli = Path(__file__).resolve().parents[1] / "Scripts/robit.py"
            cmd = ["uv", "run", "--script", str(cli), "benchmark", "--port",
                   str(server.server_port), "--runs", "3", "--tokens"]
            try:
                result = subprocess.run(cmd + ["128"], env=env, capture_output=True,
                                        text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual([c["n_predict"] for c in calls], [64, 128, 128, 128])
                self.assertEqual(calls[1], calls[3])
                self.assertFalse(calls[1]["cache_prompt"])
                report = next((Path(tmp) / "Benchmarks").glob("*.json")).read_text()
                self.assertNotIn("PRIVATE", report)
                obj = json.loads(report)
                self.assertEqual(obj["median_tps"], 53)
                if os.name == "posix":
                    self.assertEqual(obj["runs"][0]["gpus"]["0"]["min_free_mib"], 1011)
                failure = subprocess.run(cmd + ["99"], env=env, capture_output=True,
                                         text=True, timeout=60)
                self.assertNotEqual(failure.returncode, 0)
                self.assertIn("Incomplete workload", failure.stderr)
                sized = subprocess.run(cmd + ["256", "--prompt-tokens", "8192"],
                                       env=env, capture_output=True, text=True, timeout=60)
                self.assertEqual(sized.returncode, 0, sized.stderr)
                self.assertEqual([len(c["prompt"]) for c in calls[-4:]], [8192]*4)
                self.assertEqual(calls[-1]["prompt"], calls[-4]["prompt"])
                self.assertIn("Prompt median 450.00", sized.stdout)
            finally:
                server.shutdown()
                worker.join()
