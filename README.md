# Robit

A PowerShell 7 launcher for local Qwen4 chat, screenshot analysis and searchable Markdown memory. This Level 2 baseline uses keyword search. It does not create embeddings.

## Layout and privacy

Clone into a dedicated folder such as C:\AI\robit. Its parent is the data root.
Keep Context, Memories, Models, llama.cpp and RobitRuntime beside the repository.
The launcher reads eight private Markdown files from Context, injects a default
prompt only if the client supplies neither system nor developer messages, and
writes the generated Jinja template and UI/MCP settings under RobitRuntime.
The example persona Alex is fictional. Edit only your private copies.
Keep the entire data root private. Never run git init in that parent folder.

## Windows setup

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
Choose a public-safe commit identity and review staged diffs. No remote or
license has been selected. Check licenses separately for third-party assets.
