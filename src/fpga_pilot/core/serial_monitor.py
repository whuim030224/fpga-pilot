"""Optional UART serial port monitor for real FPGA hardware closed-loop testing."""

from __future__ import annotations

import time
from typing import Any


def list_serial_ports() -> list[dict[str, str]]:
    """Return available host serial/COM ports using pyserial if installed."""
    try:
        from serial.tools import list_ports  # type: ignore[import-not-found]
    except ImportError:
        return []

    ports = []
    for port in list_ports.comports():
        ports.append(
            {
                "device": str(port.device),
                "description": str(port.description),
                "hwid": str(port.hwid),
            }
        )
    return ports


def capture_uart_serial(
    port: str,
    *,
    baudrate: int = 115200,
    duration_sec: float = 2.0,
    send_text: str | None = None,
) -> dict[str, Any]:
    """Optionally send text and capture UART output from an FPGA board over serial."""
    try:
        import serial  # type: ignore[import-not-found]
    except ImportError as exc:
        return {
            "success": False,
            "error": f"pyserial is not installed ({exc}). Install with `pip install pyserial`.",
            "output": "",
        }

    duration_sec = max(0.2, min(duration_sec, 15.0))
    chunks: list[bytes] = []
    try:
        with serial.Serial(port=port, baudrate=baudrate, timeout=0.1) as ser:
            if send_text:
                ser.write(send_text.encode("utf-8"))
                ser.flush()
            deadline = time.monotonic() + duration_sec
            while time.monotonic() < deadline:
                data = ser.read(ser.in_waiting or 256)
                if data:
                    chunks.append(data)
                else:
                    time.sleep(0.05)
    except Exception as exc:
        return {
            "success": False,
            "port": port,
            "baudrate": baudrate,
            "error": str(exc),
            "output": "",
        }

    raw = b"".join(chunks)
    return {
        "success": True,
        "port": port,
        "baudrate": baudrate,
        "bytes_received": len(raw),
        "output": raw.decode("utf-8", errors="replace"),
    }
