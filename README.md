# Robit

A Python launcher with PowerShell 7 support for local Qwen4 chat, screenshot analysis and searchable Markdown memory. This Level 2 baseline uses keyword search. It does not create embeddings.

## Layout and privacy

Clone into a dedicated folder such as C:\AI\robit. Its parent is the data root.
Keep Context, Memories, Models, llama.cpp and RobitRuntime beside the repository.
The launcher reads eight private Markdown files from Context, injects a default
prompt only if the client supplies neither system nor developer messages, and
writes the generated Jinja template and UI/MCP settings under RobitRuntime.
The example persona Alex is fictional. Edit only your private copies.
Keep the entire data root private. Never run git init in that parent folder.

## Shared launcher (CachyOS first)

Use a separate checkout on each OS. Keep virtual environments, logs and generated
configuration on the native filesystem. Only model weights need to be shared.
The default data root is the checkout's parent. Set ROBIT_HOME to override it.
Use a dedicated private directory such as ~/AI. Stop the old launcher before
switching. The new launcher manages only the PID it recorded.

### CachyOS with NVIDIA

On an up-to-date installation with a working NVIDIA driver, check the package
transaction before accepting. See https://wiki.archlinux.org/title/Llama.cpp.

    nvidia-smi
    sudo pacman -S --needed uv llama-cpp ggml-cuda
    llama-server --list-devices

Check for a CUDA device. From the Linux checkout in ~/AI/robit run

    uv sync --project Services/Memory --locked --python 3.13
    uv run --script Scripts/robit.py init

Initialization copies only missing examples. For an existing installation copy
the eight private Markdown files and original Qwen4-original.jinja from the
Windows Context folder into the private ~/AI/Context folder before initialization.
Use a separate Memories folder unless deliberately migrating private notes.
Never copy the Windows .venv or generated runtime. For a fresh installation
without the template see the export instructions below.

Create ~/AI/robit.toml outside Git. Replace the path with the actual mounted
directory containing both shards and the vision projector. A read-only mount
is sufficient. Omit model_dir if using the default sibling Models layout.

    model_dir = "/mnt/windows/AI/Models/Qwen4-35B-A3B"
    profile = "cuda"
    # server = "/absolute/path/to/llama-server"
    # context_size = 32768
    # vision = false

Use the following function in your active .zshrc, adjusting the checkout path.

    robit() { uv run --script "$HOME/AI/robit/Scripts/robit.py" "$@"; }

In a new shell run

    robit doctor
    robit start --verbose
    robit status
    robit open

Check ~/AI/RobitRuntime/server.log for CUDA offload and KV buffers. Verify the
personalized prompt and memory tools in a fresh chat. Use robit restart after
editing context. Use robit stop before unmounting weights. Logs are replaced
at startup and can contain private data. The first uv run downloads psutil.
Doctor checks files, CLI flags and the MCP self-test. It cannot verify GPU fit.
If the packaged binary lacks required flags, set server to a compatible native
build. Never run this launcher with sudo.

### Native template export on Linux or macOS

Skip this if you already have the original template. Start a temporary server
with the first shard and no custom template. Adjust the model path as needed.

    llama-server -m "/mnt/windows/AI/Models/Qwen4-35B-A3B/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf" \
      --host 127.0.0.1 --port 8081 -c 4096 --n-cpu-moe 20 --load-mode mmap --lazy-mode on -ot per_layer_token_embd=CPU

From a second terminal in the checkout, after startup, run

    uv run --project Services/Memory --locked python - <<'PY'
    import json, os, pathlib, urllib.request
    root = pathlib.Path(os.getenv("ROBIT_HOME", pathlib.Path.cwd().parent)).expanduser()
    template = json.load(urllib.request.urlopen("http://127.0.0.1:8081/props"))["chat_template"]
    if not isinstance(template, str) or not template.strip():
        raise SystemExit("No native template")
    with (root / "Context/Qwen4-original.jinja").open("x", encoding="utf-8") as out:
        out.write(template)
    PY

Stop the temporary server with Ctrl+C.

### Windows and macOS

On Windows follow the original installation below. To use the shared launcher,
stop qwen first, dot-source ./Scripts/robit.ps1 and use robit doctor then
robit start. The old qwen function remains available for rollback after robit stop.
On macOS use a native Metal-enabled llama-server and uv, then follow the Unix
setup without pacman or NVIDIA checks. The experimental metal profile defaults
to 16K context and vision off. Check memory pressure before increasing context.
Use separate private data roots for work and personal installations.

Profile defaults are in Scripts/profiles.toml. Override individual settings in
the private robit.toml. The server always binds to 127.0.0.1. Change port with
the port setting. Linux smoke test after syncing the memory service follows.

    python3 -m unittest discover -s Tests

## Windows setup (original launcher)

Use PowerShell 7 (pwsh) on Windows, uv, Python 3.13 and recent llama.cpp CUDA
binaries supporting --mcp-servers-config, --lazy-mode and --chat-template-file.
Place llama-server.exe and its DLLs in the sibling llama.cpp folder.
In Models/Qwen4-35B-A3B place both UD-IQ4_XS shards and mmproj-BF16.gguf from
https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF. Defaults target a 16 GB GPU.
Adjust the argument array in Scripts/qwen.ps1 to tune for other hardware.

From the repository root:

    ./Scripts/Initialize.ps1
    uv sync --project Services/Memory --locked --python 3.13
    uv run --project Services/Memory --locked python Services/Memory/server.py --self-test

Initialization copies missing examples only. Existing users with a pristine
Context/Qwen4-original.jinja can skip the next step.

### Export the original template once on a fresh install

Start a temporary server from the repo root with the model's native template:

    $model = '../Models/Qwen4-35B-A3B/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf'
    ../llama.cpp/llama-server.exe -m $model --host 127.0.0.1 --port 8081 -c 4096 --n-cpu-moe 20 --load-mode mmap --lazy-mode on -ot per_layer_token_embd=CPU

From another pwsh terminal at the repo root:

    $template = (Invoke-RestMethod http://127.0.0.1:8081/props).chat_template
    if (-not $template) { throw 'Model template unavailable' }
    if (Test-Path ../Context/Qwen4-original.jinja) { throw 'Template already exists' }
    Set-Content ../Context/Qwen4-original.jinja -Value $template -Encoding utf8 -NoNewline

Stop the temporary server with Ctrl+C. Never re-export from a personalized server.

### Run

Stop any existing instance on port 8080 using its original launcher first.

    . ./Scripts/qwen.ps1
    qwen start
    qwen status
    qwen open
    (Invoke-RestMethod http://127.0.0.1:8080/tools) | Select-Object -ExpandProperty tool

To persist, dot-source the script by absolute path in your private profile.
Use qwen restart after editing private context. qwen stop terminates active work.
The launcher recognizes only processes with the matching model and generated template.
Verify the example name or your private settings in a fresh chat. Ask to remember
a fictional project, then retrieve it in a second chat. Inspect Memories for the
new file. No restart is necessary for dynamic notes.

## Memory and trust

The stdio MCP service provides save, read, search, list, update and delete tools.
Search requires all whitespace-separated keywords. Updates and deletions retain
old versions in Memories/.history. Back up both private folders separately.
Approval instructions are model guidance, not access control. Only run on a
trusted desktop. Keep localhost private. Local clients may access prompts via
/props and invoke tools. Do not include credentials. Review files before sharing
logs or enabling new clients.

Before publishing check git status, git ls-files and git log --format=fuller.
Choose a public-safe commit identity and review staged diffs. Check licenses separately for third-party assets.
