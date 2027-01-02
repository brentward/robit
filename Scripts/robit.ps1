#Requires -Version 7.0

function robit {
    $launcher = Join-Path $PSScriptRoot 'robit.py'

    $arguments = @(
        foreach ($argument in $args) {
            if ($argument -eq '-Verbose') {
                '--verbose'
            }
            else {
                $argument
            }
        }
    )

    uv run --script $launcher @arguments
}