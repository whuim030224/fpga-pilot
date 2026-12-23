# FPGA-Pilot Antigravity Plugin Template

To install **FPGA-Pilot** (MCP Server + `fpga-vivado-copilot` Skill) as a single toggleable plugin in Antigravity:

1. Install the Python package first:
   ```bash
   pip install -e .
   ```
2. Copy this `plugin/` folder AND `skills/fpga-vivado-copilot/` into your Antigravity plugins directory:
   - **Windows**: `%USERPROFILE%\.gemini\config\plugins\fpga-pilot\`
   - **macOS / Linux**: `~/.gemini/config/plugins/fpga-pilot/`
   ```text
   fpga-pilot/
   ├── plugin.json
   ├── mcp_config.json
   └── skills/
       └── fpga-vivado-copilot/
           └── SKILL.md
   ```
3. Update `command` (if using a Conda/venv Python) and `FPGA_PILOT_WORKSPACE` in `mcp_config.json` to point to your FPGA workspace directory.
