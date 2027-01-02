#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = ["psutil==7.2.2"]
# ///
"""Local Qwen launcher. All mutable data lives outside the checkout."""
import argparse
import json
import os
import re
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import tomllib
import urllib.request
import webbrowser

import psutil

REPO = Path(__file__).resolve().parents[1]
WIN = os.name == "nt"
HOST = "127.0.0.1"
FILES = "SYSTEM PERSONAL HARDWARE WINDOWS LINUX AI MEMORY MEMORY_RULES".split()


def read(path):
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        raise ValueError(f"Empty file: {path}")
    return text


def write(path, value):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value) if not isinstance(value, str) else value,
                   encoding="utf-8")
    tmp.replace(path)


class Launcher:
    def __init__(self):
        self.root = Path(os.getenv("ROBIT_HOME", REPO.parent)).expanduser().resolve()
        config = self.root / "robit.toml"
        options = tomllib.loads(read(config)) if config.exists() else {}

        def location(key, default):
            return (self.root / Path(options.pop(key, default)).expanduser()).resolve()

        self.external_memories = "memories" in options
        if self.external_memories and (not isinstance(options["memories"], str)
                                       or not options["memories"].strip()):
            raise ValueError("memories must be a nonempty directory path")
        self.memories = location("memories", "Memories")
        self.context = location("context", "Context")
        self.model = location("model_dir", "Models/Qwen4-35B-A3B")
        self.runtime = self.root / "RobitRuntime"
        self.state = self.runtime / "server.json"
        self.log = self.runtime / "server.log"
        self.template = self.runtime / "Qwen4-personalized.jinja"
        explicit_server = "server" in options
        self.binary = location("server", "llama.cpp/llama-server" + (".exe" if WIN else ""))
        if not explicit_server and not self.binary.exists():
            self.binary = Path(shutil.which("llama-server") or self.binary).resolve()
        self.port = options.pop("port", 8080)
        self.url = f"http://{HOST}:{self.port}"
        profile = options.pop("profile", "metal" if sys.platform == "darwin" else "cuda")
        profiles = tomllib.loads(read(REPO / "Scripts/profiles.toml"))
        self.batch_args = []
        for key in ("batch_size", "ubatch_size"):
            if key in options:
                size = options[key]
                if type(size) is not int or size <= 0:
                    raise ValueError(f"{key} must be a positive integer")
        if options.get("ubatch_size", 0) > options.get("batch_size", float("inf")):
            raise ValueError("ubatch_size cannot exceed batch_size")
        for key in ("batch_size", "ubatch_size"):
            if key in options:
                self.batch_args.extend(["--" + key.replace("_", "-"), str(options.pop(key))])
        if "fit" in options:
            fit = options.pop("fit")
            if type(fit) is not bool:
                raise ValueError("fit must be true or false")
            self.batch_args.extend(["--fit", "on" if fit else "off"])
        self.affinity = []
        for suffix in ("", "_batch"):
            mask = "cpu_mask" + suffix
            strict = "cpu_strict" + suffix
            if mask in options:
                value = options.pop(mask)
                if (not isinstance(value, str) or not re.fullmatch("[0-9a-fA-F]+", value)
                        or not int(value, 16)):
                    raise ValueError(f'{mask} must be a nonzero quoted hex mask, e.g. "555"')
                self.affinity.extend(["--" + mask.replace("_", "-"), value])
            if strict in options:
                value = options.pop(strict)
                if not isinstance(value, bool):
                    raise ValueError(f"{strict} must be true or false")
                self.affinity.extend(["--" + strict.replace("_", "-"), str(int(value))])
        self.settings = profiles[profile] | options
        if self.settings.keys() != profiles[profile].keys():
            raise ValueError(f"Unknown configuration keys: {self.settings.keys() - profiles[profile].keys()}")

    def init(self):
        self.context.mkdir(parents=True, exist_ok=True)
        for name in FILES:
            path = self.context / (name + ".md")
            if not path.exists():
                with path.open("x", encoding="utf-8") as dest:
                    dest.write(read(REPO / "Examples/Context" / path.name))
                print("Created", path)

    def prepare(self, generate):
        memory = REPO / "Services/Memory"
        python = memory / ".venv" / ("Scripts/python.exe" if WIN else "bin/python")
        service = memory / "server.py"
        service_args = [str(service), "--root", str(self.memories)]
        if self.external_memories:
            if not self.memories.is_dir() or not os.access(self.memories, os.R_OK | os.W_OK | os.X_OK):
                raise ValueError(f"Check mount and permissions for configured memories: {self.memories}")
            service_args.append("--require-existing-root")
        if not generate:
            print("Context:", self.context)
            print("Memories:", self.memories)
        model = self.model / "Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf"
        projector = self.model / "mmproj-BF16.gguf"
        s = self.settings
        paths = [self.binary, python, service, model,
                 model.with_name(model.name.replace("00001-of", "00002-of"))]
        if s["vision"]:
            paths.append(projector)
        missing = [str(p) for p in paths if not p.is_file()]
        if missing:
            raise ValueError("Missing files:\n" + "\n".join(missing))
        prompt = "\n\n---\n\n".join(read(self.context / (n + ".md")).strip() for n in FILES)
        original = read(self.context / "Qwen4-original.jinja")
        prefix = read(REPO / "Scripts/prefix.jinja")
        personalized = prefix.replace("__PROFILE_JSON__", json.dumps(prompt, ensure_ascii=False)) + original
        ui = self.runtime / "webui.json"
        mcp = self.runtime / "mcp.json"
        if generate:
            write(self.template, personalized)
            write(ui, {"pasteLongTextToFileLen": 0, "enableMcp": True})
            write(mcp, {"mcpServers": {"memory": {"command": str(python),
                   "args": service_args}}})
        else:
            help_text = subprocess.check_output([self.binary, "--help"], stderr=subprocess.STDOUT,
                                                text=True, errors="replace", timeout=30)
            for flag in ("--mcp-servers-config", "--lazy-mode", "--chat-template-file",
                         "--load-mode", "--reasoning-budget", "--ui-config-file"):
                if flag not in help_text:
                    raise ValueError(f"Check llama-server version, missing {flag}")
            if self.batch_args:
                for flag in self.batch_args[::2]:
                    if flag not in help_text.split():
                        raise ValueError(f"Check llama-server version, missing {flag}")
                print("Batch and fit:", *self.batch_args)
            if self.affinity:
                for flag in self.affinity[::2]:
                    if flag not in help_text.split():
                        raise ValueError(f"Check llama-server version, missing {flag}")
                print("CPU affinity:", *self.affinity)
            subprocess.run([python, service, "--self-test"], check=True)
            print("Server:", self.binary, "\nModel:", model, "\nSettings:", s)
            print("Context and prerequisites OK. GPU inference still needs a live test.")
        args = [self.binary, "-m", model, "--ui-config-file", ui, "--mcp-servers-config", mcp,
                "--jinja", "--chat-template-file", self.template, "-ngl", "99",
                "--load-mode", "mmap", "--lazy-mode", "on", "-ot", "per_layer_token_embd=CPU",
                "-c", s["context_size"], "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0",
                "-np", "1", "-t", s["threads"], "-tb", s["batch_threads"],
                "--temp", "1.0", "--top-p", "0.95", "--top-k", "20", "--min-p", "0.0",
                "--reasoning-budget", s["reasoning_budget"], "--host", HOST, "--port", self.port]
        if s["cpu_moe"]:
            args.extend(["--n-cpu-moe", s["cpu_moe"]])
        if s["vision"]:
            args.extend(["--mmproj", projector])
        return list(map(str, args)) + self.affinity + self.batch_args

    def recover(self):
        # Only adopt a single instance with this launcher's private runtime,
        # executable, account, model and full set of generated file arguments.
        expected = {
            "-m": self.model / "Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf",
            "--chat-template-file": self.template,
            "--mcp-servers-config": self.runtime / "mcp.json",
            "--ui-config-file": self.runtime / "webui.json",
            "--host": HOST, "--port": self.port,
        }
        owner = psutil.Process().username()
        matches = []
        for pid in psutil.pids():
            try:
                proc = psutil.Process(pid)
                args = proc.cmdline()
                if str(self.template) not in args or proc.username() != owner:
                    continue
                if Path(proc.cwd()).resolve() != self.runtime.resolve():
                    continue
                exe = Path(proc.exe()).resolve()
                if exe != self.binary:
                    # A Unix shebang script appears as the interpreter's first argument.
                    if WIN or args[1:2] != [str(self.binary)]:
                        continue
                    with self.binary.open("rb") as source:
                        if source.read(2) != b"#!":
                            continue
                if all(args.count(k) == 1 and args[args.index(k)+1:args.index(k)+2] == [str(v)]
                       for k, v in expected.items()):
                    matches.append(proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        if len(matches) > 1:
            raise ValueError("Multiple matching servers. Refusing to adopt any PID.")
        if matches:
            proc = matches[0]
            if not proc.is_running():
                raise ValueError("Server changed during discovery. Retry status.")
            write(self.state, dict(pid=proc.pid, created=proc.create_time(),
                                   exe=str(Path(proc.exe()).resolve()), port=self.port))
            print("Recovered server tracking for PID", proc.pid)
            return proc
        with socket.socket() as sock:
            sock.settimeout(0.5)
            if sock.connect_ex((HOST, self.port)) == 0:
                raise ValueError(f"Unmanaged listener on {self.url}. Refusing to control it.")
        return None

    def process(self):
        if not self.state.exists():
            return self.recover()
        data = json.loads(read(self.state))
        try:
            proc = psutil.Process(data["pid"])
            if proc.create_time() != data["created"] or proc.status() == psutil.STATUS_ZOMBIE:
                return self.recover()
            if Path(proc.exe()).resolve() != Path(data["exe"]) or str(self.template) not in proc.cmdline():
                raise ValueError("Process identity mismatch. Refusing to control this PID.")
            self.url = f"http://{HOST}:{int(data['port'])}"
            return proc
        except psutil.NoSuchProcess:
            return self.recover()

    def ready(self):
        try:
            with urllib.request.urlopen(self.url + "/health", timeout=1) as response:
                return json.load(response).get("status") == "ok"
        except (OSError, ValueError):
            return False

    def start(self, verbose):
        with socket.socket() as sock:
            if not WIN:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((HOST, self.port))
        self.runtime.mkdir(parents=True, exist_ok=True, mode=0o700)
        args = self.prepare(True)
        if verbose:
            args.extend(["-lv", "4"])
        print("Starting server. Log:", self.log, flush=True)
        with self.log.open("wb") as log:
            child = subprocess.Popen(args, cwd=self.runtime, stdin=subprocess.DEVNULL,
                                     stdout=log, stderr=log, start_new_session=not WIN,
                                     creationflags=subprocess.CREATE_NO_WINDOW if WIN else 0)
        try:
            proc = psutil.Process(child.pid)
            write(self.state, dict(pid=child.pid, created=proc.create_time(),
                                   exe=str(Path(proc.exe()).resolve()), port=self.port))
        except BaseException:
            child.terminate()
            raise
        for _ in range(120):
            if child.poll() is not None:
                raise ValueError(f"Server exited ({child.returncode}). See {self.log}")
            if self.ready():
                proc = psutil.Process(child.pid)
                write(self.state, dict(pid=child.pid, created=proc.create_time(),
                                       exe=str(Path(proc.exe()).resolve()), port=self.port))
                print("Ready", self.url, "PID", child.pid)
                return
            time.sleep(1)
        raise ValueError(f"Still loading or unavailable. Check status and {self.log}")

    def run(self, action, verbose):
        if action == "init":
            return self.init()
        if action == "doctor":
            self.prepare(False)
            return
        proc = self.process()
        if action in ("stop", "restart"):
            if proc:
                proc.terminate()
                proc.wait(timeout=30)
                print("Stopped", proc.pid)
                self.state.unlink(missing_ok=True)
            elif action == "stop":
                print("No matching server found.")
            if action == "stop":
                return
            self.url = f"http://{HOST}:{self.port}"
            proc = None
        if not proc:
            if action in ("start", "restart"):
                return self.start(verbose)
            print("No server managed by this launcher.")
            return
        if action == "open":
            if not self.ready():
                raise ValueError("Server is not ready.")
            webbrowser.open(self.url)
        else:
            print("Ready" if self.ready() else "Loading or unavailable", self.url,
                  "PID", proc.pid, "RSS %.2f GiB" % (proc.memory_info().rss / 2**30),
                  "uptime %ds" % (time.time() - proc.create_time()))
            if shutil.which("nvidia-smi"):
                subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.free,temperature.gpu,power.draw",
                                "--format=csv"], timeout=10)


if __name__ == "__main__":
    if not WIN:
        os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("action", nargs="?", default="status",
                        choices="init doctor start stop restart status open benchmark".split())
    parser.add_argument("-v", "--verbose", action="store_true")
    if "benchmark" in sys.argv[1:]:
        parser.add_argument("--runs", type=int, default=3)
        parser.add_argument("--tokens", type=int, default=1024)
        parser.add_argument("--prompt-tokens", type=int, help="Exact synthetic input length (default: original log)")
        parser.add_argument("--label", default="")
        parser.add_argument("--port", type=int)
    args = parser.parse_args()
    try:
        launcher = Launcher()
        if args.action == "benchmark":
            from robit_benchmark import benchmark
            benchmark(launcher.root, args.port or launcher.port, args)
        else:
            launcher.run(args.action, args.verbose)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, psutil.Error) as exc:
        sys.exit(f"Robit: {exc}")
