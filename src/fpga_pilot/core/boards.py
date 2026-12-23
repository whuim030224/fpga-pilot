"""Board profile registry and XDC hardware constraint safety guardrails."""

from __future__ import annotations

import json
import re
from pathlib import Path

from fpga_pilot.models import BoardProfile, XdcValidationIssue, XdcValidationResult


IOSTANDARD_VOLTAGE_MAP: dict[str, float] = {
    "LVCMOS33": 3.3,
    "LVTTL": 3.3,
    "LVCMOS25": 2.5,
    "LVDS_25": 2.5,
    "LVCMOS18": 1.8,
    "LVDS": 1.8,
    "HSTL_I_18": 1.8,
    "SSTL18_I": 1.8,
    "LVCMOS15": 1.5,
    "SSTL15": 1.5,
    "LVCMOS12": 1.2,
    "SSTL135": 1.35,
    "DIFF_SSTL135": 1.35,
    "POD12": 1.2,
}


class BoardRegistry:
    """Loads and queries JSON board profiles from disk."""

    def __init__(self, boards_dir: Path) -> None:
        self.boards_dir = boards_dir
        self._boards: dict[str, BoardProfile] = {}
        self.reload()

    def reload(self) -> None:
        self._boards.clear()
        if not self.boards_dir.exists():
            return
        for path in sorted(self.boards_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                board = BoardProfile.model_validate(data)
                self._boards[board.board_id] = board
            except Exception:
                continue

    def list_boards(self) -> list[BoardProfile]:
        return list(self._boards.values())

    def get(self, board_id: str) -> BoardProfile | None:
        return self._boards.get(board_id)

    def find_by_part(self, part: str) -> BoardProfile | None:
        part_low = part.lower().strip()
        for board in self._boards.values():
            if board.part.lower() == part_low:
                return board
        return None


_RE_DICT_PROP = re.compile(
    r"set_property\s+-dict\s*\{([^}]+)\}\s*\[get_ports\s+\{?([^\}\]]+)\}?\]",
    re.IGNORECASE,
)
_RE_SINGLE_PROP = re.compile(
    r"set_property\s+(PACKAGE_PIN|IOSTANDARD)\s+([A-Za-z0-9_]+)\s+\[get_ports\s+\{?([^\}\]]+)\}?\]",
    re.IGNORECASE,
)
_RE_CREATE_CLOCK = re.compile(
    r"create_clock\b.*?-period\s+([0-9]+(?:\.[0-9]+)?)\b.*?\[get_ports\s+\{?([^\}\]]+)\}?\]",
    re.IGNORECASE,
)


def _normalize_port(raw: str) -> str:
    return raw.strip().strip('"').strip("'")


def _infer_iostandard_voltage(iostandard: str) -> float | None:
    std = iostandard.upper().strip()
    if std in IOSTANDARD_VOLTAGE_MAP:
        return IOSTANDARD_VOLTAGE_MAP[std]
    match = re.search(r"(\d)(\d)$", std)
    if match:
        return float(f"{match.group(1)}.{match.group(2)}")
    return None


def validate_xdc_text(
    xdc_text: str,
    xdc_path: str,
    board: BoardProfile | None = None,
) -> XdcValidationResult:
    """Validate Vivado XDC constraints for pin collisions, voltage safety, and clock definitions."""
    issues: list[XdcValidationIssue] = []
    port_pins: dict[str, tuple[str, int]] = {}
    port_stds: dict[str, tuple[str, int]] = {}
    pin_owners: dict[str, tuple[str, int]] = {}
    clock_ports: dict[str, tuple[float, int]] = {}

    for lineno, raw_line in enumerate(xdc_text.splitlines(), start=1):
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue

        m_dict = _RE_DICT_PROP.search(line)
        if m_dict:
            body = m_dict.group(1)
            port = _normalize_port(m_dict.group(2))
            tokens = body.split()
            kv = dict(zip(tokens[0::2], tokens[1::2]))
            kv_upper = {k.upper(): v for k, v in kv.items()}
            if "PACKAGE_PIN" in kv_upper:
                pin = kv_upper["PACKAGE_PIN"].upper()
                if pin in pin_owners and pin_owners[pin][0] != port:
                    issues.append(
                        XdcValidationIssue(
                            severity="ERROR",
                            code="XDC-DUP-PIN",
                            line=lineno,
                            pin=pin,
                            port=port,
                            message=(
                                f"Pin {pin} is assigned to both '{pin_owners[pin][0]}' "
                                f"(line {pin_owners[pin][1]}) and '{port}' (line {lineno})."
                            ),
                            suggestion="Assign each top-level port to a unique physical FPGA pin.",
                        )
                    )
                pin_owners[pin] = (port, lineno)
                port_pins[port] = (pin, lineno)
            if "IOSTANDARD" in kv_upper:
                port_stds[port] = (kv_upper["IOSTANDARD"].upper(), lineno)
            continue

        m_single = _RE_SINGLE_PROP.search(line)
        if m_single:
            prop = m_single.group(1).upper()
            val = m_single.group(2).upper()
            port = _normalize_port(m_single.group(3))
            if prop == "PACKAGE_PIN":
                if val in pin_owners and pin_owners[val][0] != port:
                    issues.append(
                        XdcValidationIssue(
                            severity="ERROR",
                            code="XDC-DUP-PIN",
                            line=lineno,
                            pin=val,
                            port=port,
                            message=(
                                f"Pin {val} is assigned to both '{pin_owners[val][0]}' "
                                f"(line {pin_owners[val][1]}) and '{port}' (line {lineno})."
                            ),
                            suggestion="Remove the duplicate PACKAGE_PIN assignment.",
                        )
                    )
                pin_owners[val] = (port, lineno)
                port_pins[port] = (val, lineno)
            elif prop == "IOSTANDARD":
                port_stds[port] = (val, lineno)
            continue

        m_clk = _RE_CREATE_CLOCK.search(line)
        if m_clk:
            period_ns = float(m_clk.group(1))
            port = _normalize_port(m_clk.group(2))
            clock_ports[port] = (period_ns, lineno)

    all_ports = sorted(set(port_pins.keys()) | set(port_stds.keys()))

    for port in all_ports:
        pin_entry = port_pins.get(port)
        std_entry = port_stds.get(port)

        if pin_entry and not std_entry:
            issues.append(
                XdcValidationIssue(
                    severity="ERROR",
                    code="XDC-MISSING-IOSTD",
                    line=pin_entry[1],
                    pin=pin_entry[0],
                    port=port,
                    message=f"Port '{port}' (pin {pin_entry[0]}) is missing IOSTANDARD (will fail Vivado DRC NSTD-1).",
                    suggestion=f"Add IOSTANDARD (e.g., LVCMOS33) for port '{port}'.",
                )
            )
        elif std_entry and not pin_entry:
            issues.append(
                XdcValidationIssue(
                    severity="ERROR",
                    code="XDC-MISSING-PIN",
                    line=std_entry[1],
                    port=port,
                    message=f"Port '{port}' defines IOSTANDARD {std_entry[0]} without a PACKAGE_PIN (DRC UCIO-1).",
                    suggestion=f"Assign a valid PACKAGE_PIN for port '{port}'.",
                )
            )

        if board and pin_entry:
            pin, lineno = pin_entry
            board_pin = board.pins.get(pin)
            if board_pin is None:
                issues.append(
                    XdcValidationIssue(
                        severity="WARNING",
                        code="XDC-UNLISTED-PIN",
                        line=lineno,
                        pin=pin,
                        port=port,
                        message=(
                            f"Pin {pin} (port '{port}') is not in the '{board.board_id}' curated pin whitelist."
                        ),
                        suggestion="Verify pin number and bank VCCO against the official board schematic.",
                    )
                )
            else:
                if std_entry:
                    std, std_line = std_entry
                    req_v = _infer_iostandard_voltage(std)
                    if req_v is not None and abs(req_v - board_pin.vcco_v) > 0.15:
                        issues.append(
                            XdcValidationIssue(
                                severity="ERROR",
                                code="XDC-VOLTAGE-MISMATCH",
                                line=std_line,
                                pin=pin,
                                port=port,
                                message=(
                                    f"HARDWARE HAZARD: Port '{port}' on pin {pin} (Bank {board_pin.bank}, "
                                    f"VCCO={board_pin.vcco_v}V) uses {std} ({req_v}V)."
                                ),
                                suggestion=(
                                    f"Change IOSTANDARD on pin {pin} to '{board_pin.iostandard}' "
                                    f"(matches Bank {board_pin.bank} VCCO={board_pin.vcco_v}V)."
                                ),
                            )
                        )
                if board_pin.direction == "clk":
                    if port not in clock_ports:
                        issues.append(
                            XdcValidationIssue(
                                severity="WARNING",
                                code="XDC-MISSING-CLOCK",
                                line=lineno,
                                pin=pin,
                                port=port,
                                message=(
                                    f"Clock pin {pin} ('{port}') has no create_clock constraint; "
                                    "Vivado STA will leave sequential paths unconstrained."
                                ),
                                suggestion=(
                                    f"Add: create_clock -period {1000.0 / board.clock_mhz:.3f} "
                                    f"-name sys_clk [get_ports {{{port}}}]"
                                ),
                            )
                        )
                    else:
                        period_ns, clk_line = clock_ports[port]
                        expected_period = 1000.0 / board.clock_mhz
                        if abs(period_ns - expected_period) > 0.5:
                            issues.append(
                                XdcValidationIssue(
                                    severity="WARNING",
                                    code="XDC-CLOCK-FREQ-MISMATCH",
                                    line=clk_line,
                                    pin=pin,
                                    port=port,
                                    message=(
                                        f"Clock '{port}' period is {period_ns}ns "
                                        f"({1000.0 / period_ns:.2f} MHz), while board '{board.board_id}' "
                                        f"oscillator is {board.clock_mhz:.2f} MHz ({expected_period:.3f}ns)."
                                    ),
                                    suggestion="Confirm intended clock period matches the onboard oscillator.",
                                )
                            )

    error_count = sum(1 for item in issues if item.severity == "ERROR")
    warning_count = sum(1 for item in issues if item.severity == "WARNING")
    return XdcValidationResult(
        valid=error_count == 0,
        xdc_path=xdc_path,
        board_id=board.board_id if board else None,
        ports_checked=len(all_ports),
        clocks_defined=sorted(clock_ports.keys()),
        error_count=error_count,
        warning_count=warning_count,
        issues=issues,
    )
