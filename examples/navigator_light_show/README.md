# Navigator V2 Interactive 3-LED Light Show Demo

Real-hardware verified demo built end-to-end by **FPGA-Pilot + AMD/Xilinx Vivado 2025.2** on the **ALIENTEK Navigator V2 (`ATK-DF7020P`, `xc7z020clg400-2`)** board.

## Hardware Features
- **3x 8-bit Gamma-Squared PWM LEDs**: Baseboard `PL_LED0` (`H15`), `PL_LED1` (`L15`), and Core Board red `PL_LED` (`J16`).
- **4 Lighting Modes** (cycle via capacitive touch `TPAD` (`F16`) or `PL_KEY0` (`L14`)):
  1. Mode 0: Phase-shifted 3-LED smooth wave breathing
  2. Mode 1: Heartbeat double-pulse
  3. Mode 2: 3-LED comet chaser with glowing tail
  4. Mode 3: International SOS Morse beacon (`· · · — — — · · ·`)
- **3 Speed Tiers** (cycle via `PL_KEY1` (`K16`)): Medium / Fast (2x) / Slow (0.5x).
- **2-FF Synchronizer + 20 ms Hardware Debouncer** (`rtl/input_sync_debounce.sv`) filtering button/touch glitches.
- **50 ms Crisp Feedback Buzzer Chirp** (`M14`, silent on reset/idle).
- **Verified Silicon Results (Vivado 2025.2, `xc7z020clg400-2`)**:
  - Timing: **MET** (`WNS = +10.236 ns`, `WHS = +0.159 ns`, 0/300 failing endpoints)
  - Resources: `375 LUTs (0.70%)`, `166 FFs (0.16%)`, `9 IOs (7.2%)`, `1 BUFG`
  - DRC: `0 Errors`, `0 Critical Warnings`
