# Robit launcher for Linux and macOS

typeset -g ROBIT_SCRIPT_DIR="${${(%):-%x}:A:h}"

robit() {
    uv run --script "$ROBIT_SCRIPT_DIR/robit.py" "$@"
}
