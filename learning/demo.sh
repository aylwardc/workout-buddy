#!/usr/bin/env bash
# Run from a clean checkout or a source ZIP. No account, device or model required.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
python=${PYTHON:-python3}
"$python" -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else "Use Python 3.12, e.g. PYTHON=python3.12 bash learning/demo.sh")'
envdir=learning/.venv
if [[ ! -x "$envdir/bin/python" ]]; then
    "$python" -m venv "$envdir"
fi
py="$envdir/bin/python"
export PIP_DISABLE_PIP_VERSION_CHECK=1
# Keep the CPU wheel index separate. A default Linux torch install can include CUDA.
if [[ "$(uname -sm)" == "Linux x86_64" ]]; then
    "$py" -m pip install --quiet --only-binary=:all: --index-url https://download.pytorch.org/whl/cpu 'torch==2.15.0+cpu'
fi
"$py" -m pip install --quiet --only-binary=:all: -r learning/requirements.txt
"$py" -m pip check
echo "Training on two generated sets. Testing on a different day with two new sets."
"$py" -IB learning/train.py --demo "$@"
