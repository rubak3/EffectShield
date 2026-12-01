"""Install the pinned execution runtime inside this evaluator's folder."""

from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from urllib.request import Request, urlopen


PROJECT_DIR = Path(__file__).resolve().parent
RUNTIME_DIR = PROJECT_DIR / ".runtime"
DEPENDENCIES = RUNTIME_DIR / "packages"
WASM_FILE = RUNTIME_DIR / "python-3.12.0.wasm"
WASM_SHA256 = "e5dc5a398b07b54ea8fdb503bf68fb583d533f10ec3f930963e02b9505f7a763"
WASMTIME_VERSION = "51.0.0"
WASM_URL = (
    "https://github.com/vmware-labs/webassembly-language-runtimes/releases/download/"
    "python%2F3.12.0%2B20231211-040d5a6/python-3.12.0.wasm"
)


def main() -> int:
    try:
        RUNTIME_DIR.mkdir(exist_ok=True)
        if not WASM_FILE.is_file() or sha256(WASM_FILE.read_bytes()).hexdigest() != WASM_SHA256:
            request = Request(f"{WASM_URL}?download=1", headers={"User-Agent": "EffectShield benchmark setup"})
            with urlopen(request, timeout=60) as response:
                data = response.read(32 * 1024 * 1024 + 1)
            if sha256(data).hexdigest() != WASM_SHA256:
                raise ValueError("The CPython artifact did not match the pinned SHA-256 checksum.")
            pending = WASM_FILE.with_suffix(".download")
            pending.write_bytes(data)
            pending.replace(WASM_FILE)
        if not (DEPENDENCIES / f"wasmtime-{WASMTIME_VERSION}.dist-info").is_dir():
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir",
                 "--no-deps", "--target", str(DEPENDENCIES), f"wasmtime=={WASMTIME_VERSION}"],
                check=True,
            )
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Runtime setup failed. {error}", file=sys.stderr)
        return 1
    print(f"Isolated CPython runtime ready in {RUNTIME_DIR}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
