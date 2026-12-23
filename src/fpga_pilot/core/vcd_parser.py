"""Zero-dependency IEEE 1364 VCD waveform parser and ASCII timing diagram renderer."""

from __future__ import annotations

import re
from pathlib import Path

from fpga_pilot.models import WaveformInspectionResult, WaveformSignalSummary, WaveformTransition


def _format_bus_value(raw: str, width: int) -> str:
    val = raw.lower()
    if width <= 1:
        return val[-1] if val else "x"
    if any(ch in val for ch in ("x", "z", "u")):
        return val
    try:
        num = int(val, 2)
        if width <= 4:
            return val.zfill(width)
        hex_digits = (width + 3) // 4
        return f"0x{num:0{hex_digits}X}"
    except ValueError:
        return val


def _sample_value_at(
    transitions: list[tuple[int, str]],
    t: int,
) -> str:
    """Return the signal value active at timestamp `t`."""
    val = "x"
    for ts, v in transitions:
        if ts <= t:
            val = v
        else:
            break
    return val


def _render_ascii_diagram(
    selected: list[tuple[str, int, list[tuple[int, str]]]],
    t_start: int,
    t_end: int,
    timescale: str,
    width: int = 64,
) -> str:
    """Render an aligned ASCII/Unicode waveform plot across [t_start, t_end]."""
    width = max(20, min(width, 120))
    span = max(1, t_end - t_start)
    name_col = max((len(name) for name, _, _ in selected), default=8)
    name_col = min(max(name_col, 8), 28)

    # Header ruler
    t_mid = t_start + span // 2
    left_lbl = f"{t_start}"
    mid_lbl = f"{t_mid}"
    right_lbl = f"{t_end} ({timescale})"
    ruler_pad = max(1, width // 2 - len(left_lbl) - len(mid_lbl) // 2)
    ruler_pad2 = max(1, width - len(left_lbl) - ruler_pad - len(mid_lbl) - len(right_lbl))
    lines = [
        f"{'Time':<{name_col}} | {left_lbl}{' ' * ruler_pad}{mid_lbl}{' ' * ruler_pad2}{right_lbl}",
        f"{'-' * name_col}-+-{'-' * width}",
    ]

    sample_times = [t_start + int(round(i * span / max(1, width - 1))) for i in range(width)]

    for name, bit_width, transitions in selected:
        disp_name = name if len(name) <= name_col else ("…" + name[-(name_col - 1) :])
        if bit_width <= 1:
            chars: list[str] = []
            for st in sample_times:
                v = _sample_value_at(transitions, st)
                if v == "1":
                    chars.append("▔")
                elif v == "0":
                    chars.append("▁")
                elif v.lower() == "z":
                    chars.append("─")
                else:
                    chars.append("╳")
            wave = "".join(chars)
        else:
            # Multi-bit bus: show value change boundaries and formatted values
            buf = ["="] * width
            prev_val: str | None = None
            seg_start = 0
            seg_vals: list[tuple[int, int, str]] = []
            for idx, st in enumerate(sample_times):
                v = _format_bus_value(_sample_value_at(transitions, st), bit_width)
                if prev_val is None:
                    prev_val = v
                    seg_start = 0
                elif v != prev_val:
                    seg_vals.append((seg_start, idx, prev_val))
                    prev_val = v
                    seg_start = idx
            if prev_val is not None:
                seg_vals.append((seg_start, width, prev_val))

            for s_i, e_i, lbl in seg_vals:
                if s_i > 0:
                    buf[s_i] = "│"
                avail = (e_i - s_i) - (1 if s_i > 0 else 0)
                if avail >= len(lbl):
                    pos = s_i + (1 if s_i > 0 else 0) + (avail - len(lbl)) // 2
                    for k, ch in enumerate(lbl):
                        if pos + k < width:
                            buf[pos + k] = ch
                elif avail >= 2:
                    pos = s_i + (1 if s_i > 0 else 0)
                    short_lbl = lbl[: avail - 1] + "…"
                    for k, ch in enumerate(short_lbl):
                        if pos + k < width:
                            buf[pos + k] = ch
            wave = "".join(buf)

        lines.append(f"{disp_name:<{name_col}} | {wave}")

    return "\n".join(lines)


def inspect_vcd_file(
    vcd_path: Path,
    *,
    signals: list[str] | None = None,
    start_time: int | None = None,
    end_time: int | None = None,
    max_transitions: int = 40,
    max_signals: int = 12,
    render_ascii: bool = True,
    ascii_width: int = 64,
) -> WaveformInspectionResult:
    """Parse an IEEE 1364 VCD waveform file and return signal transitions + optional ASCII plot."""
    if not vcd_path.exists():
        raise FileNotFoundError(f"VCD waveform file not found: {vcd_path}")

    text = vcd_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()

    timescale = "1ns"
    scope_stack: list[str] = []
    # Map VCD symbol -> list of (full_name, leaf_name, bit_width)
    id_to_defs: dict[str, list[tuple[str, str, int]]] = {}
    all_signal_defs: list[tuple[str, str, int, str]] = []  # (full_name, leaf_name, width, sym)

    in_defs = True
    idx = 0
    n_lines = len(lines)

    while idx < n_lines and in_defs:
        line = lines[idx].strip()
        idx += 1
        if not line:
            continue

        if line.startswith("$timescale"):
            block = line
            while "$end" not in block and idx < n_lines:
                block += " " + lines[idx].strip()
                idx += 1
            m = re.search(r"\$timescale\s+(.*?)\s*\$end", block)
            if m:
                timescale = re.sub(r"\s+", "", m.group(1))
            continue

        if line.startswith("$scope"):
            parts = line.split()
            if len(parts) >= 3:
                scope_stack.append(parts[2])
            continue

        if line.startswith("$upscope"):
            if scope_stack:
                scope_stack.pop()
            continue

        if line.startswith("$var"):
            # $var wire 1 ! sys_clk $end   OR   $var reg 4 " led [3:0] $end
            block = line
            while "$end" not in block and idx < n_lines:
                block += " " + lines[idx].strip()
                idx += 1
            tokens = block.replace("$end", "").split()
            if len(tokens) >= 5:
                try:
                    bit_w = int(tokens[2])
                except ValueError:
                    bit_w = 1
                sym = tokens[3]
                leaf = tokens[4]
                if len(tokens) >= 6 and tokens[5].startswith("["):
                    leaf_display = f"{leaf}{tokens[5]}"
                else:
                    leaf_display = leaf
                full_name = ".".join(scope_stack + [leaf_display]) if scope_stack else leaf_display
                id_to_defs.setdefault(sym, []).append((full_name, leaf_display, bit_w))
                all_signal_defs.append((full_name, leaf_display, bit_w, sym))
            continue

        if "$enddefinitions" in line:
            in_defs = False
            break

    # Parse value-change section
    sym_events: dict[str, list[tuple[int, str]]] = {sym: [] for sym in id_to_defs}
    cur_time = 0
    max_time = 0

    for raw in lines[idx:]:
        s = raw.strip()
        if not s:
            continue
        if s.startswith("$"):
            # Skip $dumpvars, $dumpoff, $dumpon, $end, $comment ...
            continue
        if s.startswith("#"):
            try:
                cur_time = int(s[1:].strip())
                if cur_time > max_time:
                    max_time = cur_time
            except ValueError:
                pass
            continue

        first = s[0]
        if first in ("0", "1", "x", "X", "z", "Z"):
            val = first.lower()
            sym = s[1:].strip()
            if sym in sym_events:
                ev = sym_events[sym]
                if not ev or ev[-1][1] != val:
                    if ev and ev[-1][0] == cur_time:
                        ev[-1] = (cur_time, val)
                    else:
                        ev.append((cur_time, val))
        elif first in ("b", "B", "r", "R"):
            parts = s.split()
            if len(parts) >= 2:
                val = parts[0][1:].lower()
                sym = parts[1]
                if sym in sym_events:
                    ev = sym_events[sym]
                    if not ev or ev[-1][1] != val:
                        if ev and ev[-1][0] == cur_time:
                            ev[-1] = (cur_time, val)
                        else:
                            ev.append((cur_time, val))

    # Choose which signals to inspect
    chosen: list[tuple[str, str, int, str]] = []
    if signals:
        wanted_low = [q.lower().strip() for q in signals if q.strip()]
        seen_names: set[str] = set()
        seen_syms: set[str] = set()
        seen_leafs: set[str] = set()
        for q in wanted_low:
            # Prefer exact full or leaf match first, then substring match
            exact = [
                d for d in all_signal_defs
                if d[0].lower() == q or d[1].lower() == q or d[1].split("[", 1)[0].lower() == q
            ]
            matches = exact if exact else [d for d in all_signal_defs if q in d[0].lower()]
            # Sort shallowest hierarchy first so top-level TB wires win over duplicated DUT aliases
            matches = sorted(matches, key=lambda d: (d[0].count("."), len(d[0])))
            dedup_by_leaf = "." not in q
            for m in matches:
                leaf_base = m[1].split("[", 1)[0].lower()
                if m[0] in seen_names:
                    continue
                if dedup_by_leaf and (m[3] in seen_syms or leaf_base in seen_leafs):
                    continue
                chosen.append(m)
                seen_names.add(m[0])
                seen_syms.add(m[3])
                seen_leafs.add(leaf_base)
                if len(chosen) >= max_signals:
                    break
            if len(chosen) >= max_signals:
                break
    else:
        # Default: prefer top-level testbench signals (shallowest hierarchy) up to max_signals
        min_depth = min((d[0].count(".") for d in all_signal_defs), default=0)
        shallow = [d for d in all_signal_defs if d[0].count(".") == min_depth]
        chosen = (shallow if shallow else all_signal_defs)[:max_signals]

    win_start = max(0, start_time) if start_time is not None else 0
    win_end = min(max_time, end_time) if end_time is not None else max_time
    if win_end < win_start:
        win_end = win_start

    summaries: list[WaveformSignalSummary] = []
    ascii_inputs: list[tuple[str, int, list[tuple[int, str]]]] = []

    for full_name, leaf_name, bit_w, sym in chosen:
        events = sym_events.get(sym, [])
        init_val = _format_bus_value(_sample_value_at(events, win_start), bit_w)
        final_val = _format_bus_value(_sample_value_at(events, win_end), bit_w)

        in_window = [
            WaveformTransition(time=ts, value=_format_bus_value(v, bit_w))
            for ts, v in events
            if win_start <= ts <= win_end
        ]
        summaries.append(
            WaveformSignalSummary(
                name=full_name,
                short_name=leaf_name,
                width=bit_w,
                initial_value=init_val,
                final_value=final_val,
                transition_count=len(in_window),
                transitions=in_window[:max_transitions],
            )
        )
        # Use short_name if unique among chosen, else full_name
        ascii_inputs.append((leaf_name, bit_w, events))

    # Disambiguate duplicate short names for ASCII plot
    short_counts: dict[str, int] = {}
    for s_name, _, _ in ascii_inputs:
        short_counts[s_name] = short_counts.get(s_name, 0) + 1
    ascii_final = [
        (chosen[i][0] if short_counts[ascii_inputs[i][0]] > 1 else ascii_inputs[i][0], ascii_inputs[i][1], ascii_inputs[i][2])
        for i in range(len(ascii_inputs))
    ]

    ascii_diagram = (
        _render_ascii_diagram(ascii_final, win_start, win_end, timescale, width=ascii_width)
        if render_ascii and ascii_final
        else ""
    )

    return WaveformInspectionResult(
        vcd_path=vcd_path.resolve().as_posix(),
        timescale=timescale,
        total_duration=max_time,
        window_start=win_start,
        window_end=win_end,
        total_signals_in_file=len(all_signal_defs),
        available_signals=[d[0] for d in all_signal_defs[:50]],
        signals=summaries,
        ascii_diagram=ascii_diagram,
    )
