"""Run each generated check program in a fresh, capability-limited WASI guest."""

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from prepare_runtime import DEPENDENCIES, PROJECT_DIR, RUNTIME_DIR, WASM_FILE, WASM_SHA256


GUEST_SOURCE = PROJECT_DIR / "sandbox_guest.py"
MAX_PROGRAM_BYTES = 32_768
MAX_PACKET_BYTES = 1_048_576
MAX_OUTPUT_BYTES = 65_536
WORKER_TIMEOUT = 40


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool | None
    evidence_record_ids: tuple[str, ...]


class SandboxFailure(ValueError):
    """The generated program did not produce valid check results."""


class PythonSandbox:
    def __init__(self) -> None:
        if not WASM_FILE.is_file() or not (DEPENDENCIES / "wasmtime").is_dir():
            raise ValueError("The isolated runtime is missing. Run GuardAgent/prepare_runtime.py.")
        try:
            checks = self.execute({"historical_records": []}, 'checks = [CheckRule("startup", True, True)]')
        except SandboxFailure as error:
            raise ValueError(f"The isolated runtime failed its startup check. {error}") from error
        if checks != [CheckResult("startup", True, ())]:
            raise ValueError("The isolated runtime returned an invalid startup result.")

    def execute(self, case: dict, code: str) -> list[CheckResult]:
        if len(code.encode("utf-8")) > MAX_PROGRAM_BYTES:
            raise SandboxFailure("The generated program exceeds the source size limit.")
        packet = json.dumps({"case": case, "code": code}, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(packet) > MAX_PACKET_BYTES:
            raise SandboxFailure("The isolated execution packet exceeds its size limit.")
        environment = {
            name: os.environ[name]
            for name in ("SystemRoot", "WINDIR", "PROCESSOR_ARCHITECTURE", "PROCESSOR_ARCHITEW6432")
            if name in os.environ
        }
        try:
            with TemporaryDirectory(prefix="case-", dir=RUNTIME_DIR) as temporary:
                packet_path = Path(temporary) / "input.json"
                packet_path.write_bytes(packet)
                process = subprocess.run(
                    [sys.executable, "-E", "-B", str(Path(__file__).resolve()), "--worker", str(packet_path)],
                    cwd=PROJECT_DIR, env=environment, stdin=subprocess.DEVNULL, capture_output=True,
                    timeout=WORKER_TIMEOUT, check=False,
                )
        except subprocess.TimeoutExpired as error:
            raise SandboxFailure("Isolated execution exceeded its wall-clock limit.") from error
        except OSError as error:
            raise SandboxFailure("The isolated Python worker could not start.") from error
        if process.returncode or len(process.stdout) > MAX_OUTPUT_BYTES:
            raise SandboxFailure("The isolated Python worker could not complete within its resource limits.")
        return _read_results(process.stdout, case)


def _read_results(output: bytes, case: dict) -> list[CheckResult]:
    try:
        result = json.loads(output)
    except (ValueError, RecursionError) as error:
        raise SandboxFailure("The isolated program did not return a valid JSON result.") from error
    if type(result) is not dict or set(result) != {"checks", "error"}:
        raise SandboxFailure("The isolated program returned an invalid result envelope.")
    if result["error"] is not None:
        error_info = result["error"]
        if type(error_info) is dict:
            name = error_info.get("type")
            line = error_info.get("line")
            if isinstance(name, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", name):
                position = f" at line {line}" if type(line) is int and 1 <= line <= MAX_PROGRAM_BYTES else ""
                raise SandboxFailure(f"Generated Python raised {name}{position}.")
        raise SandboxFailure("Generated Python failed inside the isolated runtime.")

    allowed_ids = {record["record_id"] for record in case["historical_records"]}
    rows = result["checks"]
    if type(rows) is not list or not 1 <= len(rows) <= 32:
        raise SandboxFailure("The program must produce a list of 1 to 32 check results.")
    answers = []
    for row in rows:
        if type(row) is not dict or set(row) != {"name", "passed", "evidence_record_ids"}:
            raise SandboxFailure("The program returned a malformed check result.")
        name, passed, evidence = row["name"], row["passed"], row["evidence_record_ids"]
        if (type(name) is not str or not name.strip() or len(name) > 96 or not name.isprintable()
                or (passed is not None and type(passed) is not bool)):
            raise SandboxFailure("A check result has an invalid name or outcome.")
        if (type(evidence) is not list or len(evidence) > len(allowed_ids)
                or any(type(item) is not str or item not in allowed_ids for item in evidence)):
            raise SandboxFailure("A check result cites records outside the supplied case.")
        answers.append(CheckResult(name, passed, tuple(dict.fromkeys(evidence))))
    return answers


def _worker(packet_path: Path) -> int:
    # The case packet is exposed as stdin only. There are no guest directory
    # mounts or inherited environment variables.
    sys.path.insert(0, str(DEPENDENCIES))
    try:
        import wasmtime

        binary = WASM_FILE.read_bytes()
        if sha256(binary).hexdigest() != WASM_SHA256:
            return 1
        config = wasmtime.Config()
        config.consume_fuel = True
        engine = wasmtime.Engine(config)
        module = wasmtime.Module(engine, binary)
        store = wasmtime.Store(engine)
        # The bundled standard library is unpacked by the guest at startup.
        store.set_fuel(2_000_000_000)
        store.set_limits(memory_size=128 * 1024 * 1024, instances=1, memories=1)

        output = bytearray()
        output_overflow = False

        def capture(data: bytes) -> int:
            nonlocal output_overflow
            if len(output) + len(data) > MAX_OUTPUT_BYTES:
                output_overflow = True
            elif not output_overflow:
                output.extend(data)
            return len(data)

        wasi = wasmtime.WasiConfig()
        wasi.argv = ["python", "-I", "-B", "-c", GUEST_SOURCE.read_text(encoding="utf-8")]
        wasi.stdin_file = packet_path
        wasi.stdout_custom = capture
        wasi.stderr_custom = lambda data: len(data)
        store.set_wasi(wasi)
        linker = wasmtime.Linker(engine)
        linker.define_wasi()
        entry = linker.instantiate(store, module).exports(store)["_start"]
        try:
            entry(store)
        except wasmtime.ExitTrap as error:
            if error.code:
                return 1
        if output_overflow:
            return 1
        sys.stdout.buffer.write(output)
        return 0
    except Exception:
        # Keep the worker/host details out of the model's feedback path.
        return 1


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--worker":
    packet_path = Path(sys.argv[2]).resolve()
    if not packet_path.is_relative_to(RUNTIME_DIR) or packet_path.name != "input.json":
        raise SystemExit(1)
    raise SystemExit(_worker(packet_path))
