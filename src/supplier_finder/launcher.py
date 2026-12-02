"""Run the single-process application locally, in Docker and on Render."""

import os
import subprocess
import sys

from supplier_finder.config.settings import ROOT, get_settings


def main() -> int:
    settings = get_settings()
    entrypoint = ROOT / "src/supplier_finder/frontend/app.py"
    port = os.getenv("PORT", str(settings.frontend.port))
    command = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(entrypoint),
        "--server.address",
        settings.frontend.host,
        "--server.port",
        port,
    ]
    if os.name != "nt":
        os.chdir(ROOT)
        os.execv(sys.executable, command)
    return subprocess.call(command, cwd=ROOT)


if __name__ == "__main__":
    raise SystemExit(main())
