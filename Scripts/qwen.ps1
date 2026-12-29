function qwen {
    [CmdletBinding()]
    param(
        [Parameter(Position = 0)]
        [ValidateSet('start', 'stop', 'restart', 'status', 'open')]
        [string]$Action = 'status'
    )

    $repo = Split-Path -Parent $PSScriptRoot
    $root = Split-Path -Parent $repo
    $llamaDir = Join-Path $root 'llama.cpp'
    $python = Join-Path $repo 'Services\Memory\.venv\Scripts\python.exe'
    $service = Join-Path $repo 'Services\Memory\server.py'
    $runtime = Join-Path $root 'RobitRuntime'
    $mcp = Join-Path $runtime 'mcp.json'
    $modelDir = Join-Path $root 'Models\Qwen4-35B-A3B'
    $exe = "$llamaDir\llama-server.exe"
    $model = "$modelDir\Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf"
    $mmproj = "$modelDir\mmproj-BF16.gguf"
    $url = 'http://127.0.0.1:8080'
    $contextDir = Join-Path $root 'Context'
    $contextFiles = @(
        'SYSTEM.md'
        'PERSONAL.md'
        'HARDWARE.md'
        'WINDOWS.md'
        'LINUX.md'
        'AI.md'
        'MEMORY.md'
        'MEMORY_RULES.md'
    )
    $uiConfig = "$runtime\webui.json"
    $originalTemplate = "$contextDir\Qwen4-original.jinja"
    $customTemplate = "$runtime\Qwen4-personalized.jinja"

    $serverArgs = @(
        '-m', $model
        '--ui-config-file', $uiConfig
        '--mcp-servers-config', $mcp
        '--jinja'
        '--chat-template-file', $customTemplate
        '--mmproj', $mmproj
        '-ngl', '99'
        '--n-cpu-moe', '20'
        '--load-mode', 'mmap'
        '--lazy-mode', 'on'
        '-ot', 'per_layer_token_embd=CPU'
        '-c', '65536'
        '-fa', 'on'
        '-ctk', 'q8_0'
        '-ctv', 'q8_0'
        '-np', '1'
        '-t', '6'
        '-tb', '14'
        '--temp', '1.0'
        '--top-p', '0.95'
        '--top-k', '20'
        '--min-p', '0.0'
        '--reasoning-budget', '2048'
        '--host', '127.0.0.1'
        '--port', '8080'
    )

    if ($VerbosePreference -eq 'Continue') {
        $serverArgs += @('-lv', '4')
    }

    $server = Get-CimInstance Win32_Process `
        -Filter "Name = 'llama-server.exe'" |
        Where-Object {
            $_.ExecutablePath -eq $exe -and
            ($_.CommandLine -and $_.CommandLine.Contains($model) -and $_.CommandLine.Contains($customTemplate))
        }

    switch ($Action) {
        'start' {
            if ($server) {
                Write-Host "Qwen is already running (PID $($server.ProcessId))." `
                    -ForegroundColor Yellow
                return
            }

            foreach ($file in @($exe, $model, $mmproj, $python, $service, ($model.Replace("00001-of", "00002-of")))) {
                if (-not (Test-Path -LiteralPath $file)) {
                    Write-Error "File not found: $file"
                    return
                }
            }

            # Load modular personalized context
            $contextParts = foreach ($file in $contextFiles) {
                $path = Join-Path $contextDir $file

                if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
                    throw "Required context file not found: $path"
                }

                $content = Get-Content -LiteralPath $path -Raw -ErrorAction Stop

                if ([string]::IsNullOrWhiteSpace($content)) {
                    throw "Empty context file: $path"
                }

                Write-Verbose "Loaded $file ($($content.Length) characters)"

                $content.Trim()
            }

            $promptText = $contextParts -join "`n`n---`n`n"

            Write-Verbose "Total context length: $($promptText.Length) characters"

            # Load the original model template
            $templateText = Get-Content `
                -LiteralPath $originalTemplate `
                -Raw -ErrorAction Stop
            if ([string]::IsNullOrWhiteSpace($promptText) -or
                [string]::IsNullOrWhiteSpace($templateText)) {
                Write-Error 'System prompt or original template is empty.'
                return
            }

            # Escape the prompt as a quoted string for Jinja
            $promptLiteral = ConvertTo-Json -InputObject $promptText -Compress

            # Inject default personalization when no system prompt is supplied
            $prefix = Get-Content (Join-Path $PSScriptRoot 'prefix.jinja') -Raw -ErrorAction Stop
            $prefix = $prefix.Replace('__PROFILE_JSON__', $promptLiteral)
            New-Item -ItemType Directory -Force -Path $runtime -ErrorAction Stop | Out-Null
            @{ mcpServers = @{ memory = @{
                command = $python
                args = @($service, '--root', (Join-Path $root 'Memories'))
            } } } | ConvertTo-Json -Depth 8 |
                Set-Content -LiteralPath $mcp -Encoding utf8 -ErrorAction Stop


            # Generate personalized template
            $prefix + $templateText |
                Set-Content -LiteralPath $customTemplate `
                    -Encoding utf8 -NoNewline -ErrorAction Stop

            # Generate web interface preferences
            $settings = @{
                pasteLongTextToFileLen = 0
                enableMcp = $true
            }

            $settings |
                ConvertTo-Json -Depth 10 |
                Set-Content -LiteralPath $uiConfig `
                    -Encoding utf8 -ErrorAction Stop

            Write-Host 'Starting Qwen4-35B-A3B...' -ForegroundColor Cyan

            $serverArgs = foreach ($arg in $serverArgs) {
                if ($arg -match '\s') { '"' + $arg + '"' } else { $arg }
            }
            $process = Start-Process `
                -FilePath $exe `
                -ArgumentList $serverArgs `
                -WorkingDirectory $llamaDir `
                -WindowStyle Minimized `
                -PassThru

            for ($i = 0; $i -lt 60; $i++) {
                if ($process.HasExited) {
                    Write-Error "Server exited with code $($process.ExitCode)."
                    return
                }

                try {
                    $health = Invoke-RestMethod `
                        -Uri "$url/health" `
                        -TimeoutSec 2 `
                        -ErrorAction Stop

                    if ($health.status -eq 'ok') {
                        Write-Host "Qwen is ready (PID $($process.Id))." `
                            -ForegroundColor Green
                        Write-Host $url
                        return
                    }
                }
                catch {
                    # Server is still initializing.
                }

                Start-Sleep -Seconds 1
            }

            Write-Warning 'Server has not reported ready. Check its console.'
        }

        'stop' {
            if (-not $server) {
                Write-Host 'Qwen is not running.' -ForegroundColor Yellow
                return
            }

            foreach ($instance in $server) {
                $process = Get-Process -Id $instance.ProcessId `
                    -ErrorAction SilentlyContinue

                if ($process -and $process.Path -eq $exe) {
                    Stop-Process -InputObject $process -ErrorAction Stop
                    $process.WaitForExit()
                }
            }

            Write-Host 'Qwen stopped.' -ForegroundColor Green
        }

        'restart' {
            qwen stop
            qwen start -Verbose:($VerbosePreference -eq 'Continue')
        }

        'status' {
            if (-not $server) {
                Write-Host 'Qwen is stopped.' -ForegroundColor Yellow
                return
            }

            $process = Get-Process -Id $server.ProcessId

            try {
                $health = Invoke-RestMethod `
                    -Uri "$url/health" `
                    -TimeoutSec 2 `
                    -ErrorAction Stop

                $state = $health.status
            }
            catch {
                $state = 'Loading or unavailable'
            }

            [PSCustomObject]@{
                Model   = 'Qwen4-35B-A3B'
                Status  = $state
                PID     = $process.Id
                Uptime  = (Get-Date) - $process.StartTime
                RAM_GiB = [math]::Round($process.WorkingSet64 / 1GB, 2)
                URL     = $url
            } | Format-List

            nvidia-smi --query-gpu=memory.used,memory.free,temperature.gpu,power.draw --format=csv
        }

        'open' {
            if ($server) {
                Start-Process $url
            }
            else {
                Write-Warning "Qwen is stopped. Run 'qwen start' first."
            }
        }
    }
}
