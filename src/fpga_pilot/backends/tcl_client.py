"""Thread-safe hex-framed TCP client for vivado_bridge.tcl."""

from __future__ import annotations

import os
import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path

from fpga_pilot.models import TclExecutionResult


class TclBridgeError(RuntimeError):
    """Raised when the Vivado Tcl TCP bridge cannot be reached or returns a protocol error."""


class VivadoTclClient:
    """Client for the localhost hex-framed Tcl bridge (`tcl/vivado_bridge.tcl`)."""

    def __init__(self, host: str = "127.0.0.1", port: int = 9999, timeout_sec: float = 120.0) -> None:
        self.host = host
        self.port = port
        self.timeout_sec = timeout_sec
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None

    @staticmethod
    def _hex_encode(text: str) -> str:
        return text.encode("utf-8").hex()

    @staticmethod
    def _hex_decode(hex_str: str) -> str:
        if not hex_str:
            return ""
        return bytes.fromhex(hex_str).decode("utf-8", errors="replace")

    def _roundtrip(self, opcode: str, payload: str | None = None, *, timeout: float | None = None) -> tuple[bool, str]:
        req_id = uuid.uuid4().hex[:8]
        if payload is None:
            wire = f"{opcode} {req_id}\n"
        else:
            wire = f"{opcode} {req_id} {self._hex_encode(payload)}\n"

        eff_timeout = timeout if timeout is not None else self.timeout_sec

        with self._lock:
            try:
                with socket.create_connection((self.host, self.port), timeout=min(5.0, eff_timeout)) as sock:
                    sock.settimeout(eff_timeout)
                    sock.sendall(wire.encode("utf-8"))
                    chunks: list[bytes] = []
                    while True:
                        chunk = sock.recv(65536)
                        if not chunk:
                            break
                        chunks.append(chunk)
                        if b"\n" in chunk:
                            break
            except OSError as exc:
                raise TclBridgeError(
                    f"Cannot connect to Vivado Tcl bridge at {self.host}:{self.port}: {exc}"
                ) from exc

        raw_line = b"".join(chunks).decode("utf-8", errors="replace").splitlines()
        if not raw_line:
            raise TclBridgeError("Empty response from Vivado Tcl bridge.")

        parts = raw_line[0].strip().split(" ", 2)
        if len(parts) < 2:
            raise TclBridgeError(f"Malformed response from Vivado Tcl bridge: {raw_line[0]!r}")

        status = parts[0]
        reply_id = parts[1]
        hex_body = parts[2] if len(parts) >= 3 else ""

        if reply_id != req_id:
            raise TclBridgeError(f"Response ID mismatch (expected {req_id}, got {reply_id}).")

        decoded = self._hex_decode(hex_body)
        return (status == "OK", decoded)

    def ping(self, timeout: float = 2.0) -> bool:
        try:
            ok, payload = self._roundtrip("PING", timeout=timeout)
            return ok and payload.strip() == "PONG"
        except TclBridgeError:
            return False

    def info(self, timeout: float = 5.0) -> dict[str, str]:
        ok, payload = self._roundtrip("INFO", timeout=timeout)
        if not ok:
            raise TclBridgeError(f"INFO failed: {payload}")
        parsed: dict[str, str] = {}
        for item in payload.split(";"):
            if "=" in item:
                k, v = item.split("=", 1)
                parsed[k.strip()] = v.strip()
        return parsed

    def execute(self, tcl_script: str, *, timeout: float | None = None) -> TclExecutionResult:
        start = time.monotonic()
        try:
            ok, payload = self._roundtrip("EXEC", tcl_script, timeout=timeout)
            elapsed = round(time.monotonic() - start, 3)
            if ok:
                return TclExecutionResult(
                    success=True,
                    command=tcl_script,
                    output=payload,
                    elapsed_sec=elapsed,
                    mode="socket",
                )
            return TclExecutionResult(
                success=False,
                command=tcl_script,
                output="",
                error=payload,
                elapsed_sec=elapsed,
                mode="socket",
            )
        except TclBridgeError as exc:
            return TclExecutionResult(
                success=False,
                command=tcl_script,
                output="",
                error=str(exc),
                elapsed_sec=round(time.monotonic() - start, 3),
                mode="socket",
            )

    def spawn_headless(
        self,
        vivado_exe: str,
        bridge_script: Path,
        *,
        workdir: Path,
        startup_timeout_sec: float = 45.0,
    ) -> dict[str, str]:
        """Launch a persistent headless Vivado Tcl bridge process and wait until ready."""
        if self.ping(timeout=1.5):
            return self.info()

        if not bridge_script.exists():
            raise FileNotFoundError(f"Vivado Tcl bridge script not found: {bridge_script}")

        workdir.mkdir(parents=True, exist_ok=True)
        log_path = workdir / "fpga_pilot_vivado_bridge.log"
        cmd = [
            vivado_exe,
            "-mode",
            "tcl",
            "-nojournal",
            "-log",
            str(log_path),
            "-source",
            str(bridge_script),
            "-tclargs",
            "--port",
            str(self.port),
            "--headless",
        ]
        env = os.environ.copy()
        env["FPGA_PILOT_TCL_PORT"] = str(self.port)
        env["FPGA_PILOT_HEADLESS"] = "1"

        self._proc = subprocess.Popen(
            cmd,
            cwd=str(workdir),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            text=True,
        )

        deadline = time.monotonic() + startup_timeout_sec
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                raise TclBridgeError(
                    f"Headless Vivado exited early with code {self._proc.returncode}. Check {log_path}"
                )
            if self.ping(timeout=1.0):
                return self.info()
            time.sleep(0.5)

        raise TclBridgeError(
            f"Timed out waiting {startup_timeout_sec}s for headless Vivado bridge on {self.host}:{self.port}."
        )

    def shutdown(self) -> bool:
        try:
            ok, _ = self._roundtrip("SHUTDOWN", timeout=3.0)
            return ok
        except TclBridgeError:
            return False
