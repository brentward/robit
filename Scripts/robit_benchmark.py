"""Repeatable text benchmark against a running local llama-server."""
import hashlib
import json
import math
import platform
import shutil
import statistics
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import psutil

PROMPT = "Review this synthetic service log.\n" + "".join(
    f"job={i} attempts={1+i%3} latency={20+i%17}ms status={'retry' if i%7==0 else 'ok'}\n"
    for i in range(64)
) + "Write a detailed Python implementation of a parser with tests and explain its design.\n"
GPU_FIELDS = ("index", "utilization.gpu", "memory.used", "memory.free", "power.draw",
              "temperature.gpu", "clocks.sm")
GPU_KEYS = ("index", "gpu_pct", "used_mib", "free_mib", "watts", "temp_c", "sm_mhz")
FLAGS = ("--batch-size", "-b", "--ubatch-size", "-ub", "--fit", "-fit",
         "--n-cpu-moe", "-ncmoe", "-t", "-tb", "-c", "-ngl", "-ctk", "-ctv", "-fa",
         "--cpu-mask", "--cpu-mask-batch", "--cpu-strict", "--cpu-strict-batch",
         "--load-mode", "--lazy-mode", "--reasoning-budget", "-np")


class LocalOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(port, endpoint, body=None):
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), LocalOnly())
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}/{endpoint}", data,
                                 {"Content-Type": "application/json"})
    with client.open(req, timeout=600 if body else 5) as response:
        return json.load(response)


def command(*args):
    try:
        return subprocess.check_output(args, text=True, timeout=4,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def profile():
    if platform.system() == "Windows":
        return command("powercfg", "/getactivescheme")
    return command("powerprofilesctl", "get") if shutil.which("powerprofilesctl") else None


def server(port):
    try:
        for conn in psutil.net_connections("tcp"):
            if conn.status == "LISTEN" and conn.laddr.port == port and conn.pid and (
                    conn.laddr.ip in ("127.0.0.1", "0.0.0.0")):
                return psutil.Process(conn.pid)
    except (psutil.Error, OSError):
        pass
    return None


def settings(proc):
    if proc is None:
        return {}
    try:
        args = proc.cmdline()
        result = {"pid": proc.pid, "vision": "--mmproj" in args}
        for i, arg in enumerate(args[:-1]):
            if arg in FLAGS:
                result[arg] = args[i+1]
            elif arg == "-m":
                result["model"] = Path(args[i+1]).name
        return result
    except psutil.Error:
        return {}


def sample_gpu(pipe, rows, start):
    for line in pipe:
        fields = line.strip().split(",")
        if len(fields) != len(GPU_KEYS):
            continue
        row = {"s": time.monotonic() - start}
        for key, value in zip(GPU_KEYS, fields):
            try:
                row[key] = float(value)
            except ValueError:
                row[key] = None
        if row["index"] is not None:
            rows.append(row)


def sample_host(stop, rows, start, proc):
    psutil.cpu_percent()
    while not stop.wait(.25):
        row = {"s": time.monotonic() - start, "cpu_pct": psutil.cpu_percent(),
               "available_gib": psutil.virtual_memory().available / 2**30}
        if proc:
            try:
                row["server_rss_gib"] = proc.memory_info().rss / 2**30
            except psutil.Error:
                proc = None
        rows.append(row)


def summary(rows, specs):
    result = {}
    for key, func in specs.items():
        values = [row[key] for row in rows if row.get(key) is not None]
        if values:
            result[func.__name__ + "_" + key] = round(func(values), 2)
    return result


def measure(port, proc, payload):
    host, gpu = [], []
    stop = threading.Event()
    monitor = None
    start = time.monotonic()
    thread = threading.Thread(target=sample_host, args=(stop, host, start, proc), daemon=True)
    thread.start()
    try:
        if shutil.which("nvidia-smi"):
            try:
                monitor = subprocess.Popen(["nvidia-smi", "--query-gpu=" + ",".join(GPU_FIELDS),
                    "--format=csv,noheader,nounits", "-lms", "250"], stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, text=True)
            except OSError:
                pass
            if monitor:
                reader = threading.Thread(target=sample_gpu, args=(monitor.stdout, gpu, start),
                                          daemon=True)
                reader.start()
        begin = time.monotonic()
        result = request(port, "completion", payload)
        end = time.monotonic()
    finally:
        stop.set()
        thread.join()
        if monitor:
            monitor.terminate()
            try:
                monitor.wait(timeout=3)
            except subprocess.TimeoutExpired:
                monitor.kill()
                monitor.wait()
            reader.join(timeout=2)
            monitor.stdout.close()
    try:
        timings = result["timings"]
        pp, tg = timings["prompt_per_second"], timings["predicted_per_second"]
        n, count = timings["prompt_n"], timings["predicted_n"]
        if not all(math.isfinite(x) and x > 0 for x in (pp, tg, n, count)):
            raise ValueError("Invalid timings")
    except (KeyError, TypeError) as exc:
        raise ValueError("Missing llama.cpp timings from /completion") from exc
    if count != payload["n_predict"] or result.get("truncated"):
        raise ValueError(f"Incomplete workload: prompt={n}, generated={count}. Check context and limits.")
    host = [r for r in host if begin-start <= r["s"] <= end-start]
    gpu = [r for r in gpu if begin-start <= r["s"] <= end-start]
    stats = summary(host, {"cpu_pct": statistics.mean, "available_gib": min, "server_rss_gib": max})
    devices = {}
    for index in sorted({r["index"] for r in gpu}):
        devices[int(index)] = summary([r for r in gpu if r["index"] == index],
            {"free_mib": min, "used_mib": max, "gpu_pct": statistics.mean,
             "watts": statistics.mean, "temp_c": max, "sm_mhz": statistics.mean})
    return dict(timings=timings, wall_s=round(end-begin, 3), host=stats, gpus=devices,
                host_samples=host, gpu_samples=gpu)


def sized_prompt(port, count):
    # Keep the question at the end even when truncating the synthetic log.
    def encode(text):
        tokens = request(port, "tokenize", {"content": text, "add_special": False}).get("tokens")
        if not tokens or not all(type(t) is int for t in tokens):
            raise ValueError("Expected token IDs from llama-server /tokenize.")
        return tokens

    log, question = PROMPT.rsplit("Write a detailed", 1)
    suffix = encode("Write a detailed" + question)
    if len(suffix) >= count:
        raise ValueError("Requested input too short for benchmark question.")
    block = encode(log)
    copies, extra = divmod(count - len(suffix), len(block))
    return block * copies + block[:extra] + suffix


def benchmark(root, port, args):
    if not 1 <= port <= 65535:
        raise ValueError("Invalid server port")
    if not 1 <= args.runs <= 30 or not 32 <= args.tokens <= 8192:
        raise ValueError("Use 1–30 runs and 32–8192 generated tokens.")
    if request(port, "health").get("status") != "ok":
        raise ValueError("Wait for llama-server to become ready.")
    proc = server(port)
    props = request(port, "props")
    prompt = PROMPT
    workload = "log-v1"
    if args.prompt_tokens is not None:
        size = args.prompt_tokens
        if not 128 <= size <= 262144:
            raise ValueError("Use 128–262144 prompt tokens.")
        context = props.get("default_generation_settings", {}).get("n_ctx")
        if context and size + max(64, args.tokens) >= int(context):
            raise ValueError(f"Prompt and output need more room in the {context}-token context.")
        prompt = sized_prompt(port, size)
        workload = "log-token-ids-v1"
    encoded = prompt if isinstance(prompt, str) else json.dumps(prompt, separators=(",", ":"))
    info = settings(proc)
    info.setdefault("model", Path(props.get("model_path") or "unknown").name)
    build = props.get("build_info")
    if isinstance(build, dict):
        build = {k: build[k] for k in ("version", "build_number", "commit") if k in build}
    payload = dict(n_predict=args.tokens, temperature=0, seed=42, ignore_eos=True,
                   cache_prompt=False, stream=False)
    now = datetime.now(timezone.utc)
    report = dict(workload=workload, prompt_sha256=hashlib.sha256(encoded.encode()).hexdigest(),
                  utc=now.isoformat(), label=args.label, system=platform.system(),
                  release=platform.release(), server=info, build=build, parameters=payload,
                  power_profile=profile(), runs=[])
    if platform.system() == "Linux":
        for name in ("scaling_driver", "scaling_governor", "energy_performance_preference"):
            try:
                report[name] = (Path("/sys/devices/system/cpu/cpu0/cpufreq") / name).read_text().strip()
            except OSError:
                pass
    if shutil.which("nvidia-smi"):
        report["gpu_driver"] = command("nvidia-smi", "--query-gpu=index,name,driver_version",
                                       "--format=csv,noheader")
    folder = root / "Benchmarks"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / now.strftime("%Y%m%dT%H%M%S-%fZ.json")
    print("Server:", info, "Power profile:", report["power_profile"] or "unknown")
    print("Report:", path)
    print("Warming up (excluded)...", flush=True)
    warm = request(port, "completion", dict(payload, prompt=prompt, n_predict=64))
    expected = warm.get("timings", {}).get("prompt_n", 0)
    if expected < 100 or warm.get("truncated"):
        raise ValueError("Unexpected prompt length. Check server cache and context.")
    if args.prompt_tokens is not None and expected != args.prompt_tokens:
        raise ValueError(f"Expected {args.prompt_tokens} prompt tokens, server evaluated {expected}.")
    report["prompt_tokens"] = expected
    print(f"Input: {expected} tokens; output: {args.tokens} tokens per run.", flush=True)
    rates = []
    for i in range(args.runs):
        if profile() != report["power_profile"] or (proc and not proc.is_running()):
            raise ValueError("Power profile or server changed. Repeat benchmark.")
        run = measure(port, proc, dict(payload, prompt=prompt))
        if profile() != report["power_profile"] or (proc and not proc.is_running()):
            raise ValueError("Power profile or server changed during generation.")
        t = run["timings"]
        if t["prompt_n"] != expected or t.get("cache_n", 0):
            raise ValueError("Prompt evaluation count changed. Check server cache.")
        rates.append(t["predicted_per_second"])
        report["runs"].append(run)
        report["median_tps"] = statistics.median(rates)
        report["median_prompt_tps"] = statistics.median(
            r["timings"]["prompt_per_second"] for r in report["runs"])
        report["requested_runs"] = args.runs
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(report, indent=2), encoding="utf-8")
        tmp.replace(path)
        print(f"{i+1}/{args.runs}: prompt {t['prompt_per_second']:.2f} t/s, "
              f"generation {rates[-1]:.2f} t/s, wall {run['wall_s']}s", flush=True)
        print("Host:", run["host"], "GPU:", run["gpus"] or "unavailable")
    print(f"Prompt median {report['median_prompt_tps']:.2f} t/s")
    print(f"Generation median {statistics.median(rates):.2f} t/s "
          f"(range {min(rates):.2f}–{max(rates):.2f}).")
