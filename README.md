# FPGA-Pilot

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![MCP Compatible](https://img.shields.io/badge/MCP-22%20Tools%20%7C%204%20Resources%20%7C%203%20Prompts-brightgreen.svg)](https://modelcontextprotocol.io/)
[![EDA: AMD Vivado](https://img.shields.io/badge/EDA-AMD%2FXilinx%20Vivado-ED1C24.svg)](https://www.amd.com/)

**开源、可扩展的 AI 驱动 FPGA 开发 MCP Server、工程方法论 Skill 与平台核心。**  
*An open-source Model Context Protocol (MCP) server, closed-loop engineering skill, and extensible platform core that lets AI coding agents (Claude Code, Antigravity, Cursor, etc.) directly drive AMD/Xilinx Vivado, run fast HDL simulations, inspect VCD waveforms, enforce hardware pin/voltage safety guardrails, and close timing.*

---

## 核心特性 (Key Features)

1. **零冷启动 Vivado 常驻 Tcl TCP 桥接（[tcl/vivado_bridge.tcl](tcl/vivado_bridge.tcl)）**
   - 纯 Tcl 8.5/8.6 实现，**零第三方包依赖**，单行十六进制 UTF-8 帧协议天然规避 Windows 反斜杠与花括号转义问题。
   - 同时支持 **Vivado GUI 实时观赏模式**（在 Vivado Tcl Console 输入一行 `source`，实时观看 AI 建工程、加源码、跑综合、打开芯片物理布线图）与 **Headless 后台常驻模式**。
2. **快慢双循环验证 + AI 读波形图（`inspect_waveform`）**
   - 先走秒级快循环：`Verilator` / Vivado `xvlog` + 内置零依赖 RTL 静态检查器（捕获 `always_ff` 阻塞赋值、`always_comb` 非阻塞赋值和 Latch 隐患）→ `iverilog` / Vivado `xsim` 周期精确仿真。
   - **内置 IEEE 1364 `.vcd` 波形解析器**：AI 可直接按时间窗口提取任意信号跳变时间表并渲染对齐的 ASCII 时序波形图，真正做到“自己仿真 → 扒波形查时序错位 → 自动修 RTL”。
3. **防烧板硬件安全护栏（Board Profiles + XDC Validator + 烧录硬锁）**
   - 内置 5 款开发板引脚与 Bank VCCO 电压档案（含官方原理图逐一核对的 **正点原子领航者 V2 Zynq-7020**、`Arty A7-35T`、`Basys 3`、`PYNQ-Z2`、`ZCU104`，支持 JSON 自由扩展）。
   - `validate_xdc_constraints` 自动拦截**重复引脚**、**缺失 `IOSTANDARD`/`PACKAGE_PIN`**、**Bank VCCO 电压不匹配（防烧板）**及漏写 `create_clock`。
   - `program_fpga` 默认锁定只读扫描，写入真实硬件必须显式传入 `confirm_hardware_write=True`。
4. **高信噪比 Vivado 报告压缩**
   - 将数千行 `.rpt` / `.log` 压缩提炼为结构化 JSON：时序（`WNS`/`TNS`/`WHS`/Top-N 关键路径与流水线优化建议）、资源（`LUT`/`FF`/`BRAM`/`DSP`/`IO` 拥塞预警）、DRC 与去重告警修复提示。
5. **配套工程方法论 Skill + 预留 Web 平台 REST API**
   - 配套 [skills/fpga-vivado-copilot/SKILL.md](skills/fpga-vivado-copilot/SKILL.md) 固化 6 阶段闭环硬件开发 SOP。
   - MCP Server 与 Starlette HTTP REST API（`/api/v1/*`）共用同一套 `FpgaPilotService`，支持离线 `MockVivadoBackend`（没装 Vivado 也能完整开发与测试）。

---

## 系统架构 (Architecture)

```text
AI Coding Agent (Antigravity / Claude Code / Cursor)     OR     Web Dashboard (Phase 3)
                         │                                                 │
            MCP Protocol (stdio / Streamable HTTP)            HTTP JSON REST API (/api/v1/*)
                         └────────────────────────┬────────────────────────┘
                                                  ▼
                         FpgaPilotService (统一编排层 + 路径沙箱 + 异步任务池)
                         ├── BoardRegistry & XDC 电压/引脚防烧板护栏
                         ├── VCD Waveform Inspector (AI 读波形 + ASCII 时序图)
                         ├── High-SNR Parsers (Timing / Utilization / DRC / Log)
                         └── Pluggable FpgaBackend Adapter
                               ├── VivadoBackend (GUI 实时 Socket / Headless / Batch)
                               ├── OpenSim Fast-Loop (Verilator / iverilog / Vivado xsim)
                               └── MockVivadoBackend (零 EDA 离线仿真与 CI 测试)
```

---

## 实测效果展示 (Real Hardware Verified)

已在 **Windows 11 + AMD/Xilinx Vivado 2025.2 + 正点原子领航者 V2（`xc7z020clg400-2`）** 真机上完成端到端闭环验证（完整源码见 [examples/navigator_light_show/](examples/navigator_light_show/)）：

- **AI 自动解析真实 Vivado `xsim` 生成的 `.vcd` 波形图**（验证 1 拍按键毛刺被硬件消抖过滤、电容触摸切 4 种模式、按键切 3 档速度、50 ms 蜂鸣器自动停响）：

```text
Time         | 0                            1225000               2450000 (1ps)
-------------+-----------------------------------------------------------------
sys_rst_n    | ▁▁▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
key0_n       | ▔▔▔▔▁▔▔▔▔▔▔▔▔▔▔▔▁▁▁▔▔▔▔▔▔▔▔▔▔▔▔▔▔▁▁▁▔▔▔▁▁▁▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
key1_n       | ▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▁▁▁▔▔▔▁▁▁▔▔▔▁▁▁▔▔▔▔
touch_key    | ▁▁▁▁▁▁▁▁▔▔▔▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁
mode_q[1:0]  | x│===00====│==01===│======10=======│=11==│==========00==========
speed_q[1:0] | x│======================00======================│=01==│=10==│00=
beep         | ╳▁▁▁▁▁▁▁▁▁▁▔▔▔▁▁▁▁▁▔▔▔▁▁▁▁▁▁▁▁▁▁▁▁▁▔▔▔▁▁▁▔▔▔▁▁▁▁▔▔▔▁▁▁▔▔▔▁▁▁▔▔▔▁
```

- **实板布局布线指标**：`WNS = +10.236 ns`、`WHS = +0.159 ns`（300 条路径 0 违例）、`LUT 375 (0.70%)`、`FF 166 (0.16%)`、`0 Errors / 0 Critical Warnings`，上板实测三灯波浪呼吸/心跳/跑马/SOS、电容触摸与蜂鸣器反馈全部正常！

---

## 22 个 MCP 工具一览 (MCP Tool Catalog)

| 分类 | 工具名 | 说明 |
| :--- | :--- | :--- |
| **环境与会话** | `get_environment_status` | 自动探测 Vivado 路径/版本、Tcl 桥接、快循环仿真器与板卡档案 |
| | `connect_vivado_session` | 连接 Vivado GUI 实时桥接 (`socket`) 或自动拉起后台常驻进程 (`headless`) |
| | `list_boards` | 列出内置及自定义开发板档案（型号、时钟、Bank 电压与引脚白名单） |
| **工程与源码** | `create_project` / `open_project` | 新建或打开 `.xpr` 工程，自动规范 `rtl/` `tb/` `constr/` `reports/` `sim/` 目录 |
| | `write_hdl_file` / `read_project_file` | 沙箱内安全读写 RTL / TB / XDC 文件并可选自动加入 Vivado fileset |
| | `add_project_files` | 向工程批量注册源码、仿真文件、约束文件并设置顶层模块 |
| **快循环验证** | `lint_rtl` | 优先调用 `verilator` / `xvlog` + 内置 RTL 静态检查器 |
| | `run_simulation` | 驱动 `iverilog` / Vivado `xsim` / `mock` 执行自检仿真并产出 `.vcd` |
| | `inspect_waveform` | **解析 `.vcd` 波形**，输出时间窗口内跳变记录与 ASCII 时序图 |
| | `validate_xdc_constraints` | 按板卡档案校验重复引脚、缺失标准、**Bank VCCO 电压冲突**与时钟约束 |
| **综合与实现** | `run_synthesis` / `run_implementation` | 异步/同步执行 `synth_1`、`impl_1` 及可选 `write_bitstream` |
| | `get_job_status` / `list_jobs` | 轮询后台长任务进度、耗时、实时日志尾部与结构化结果 |
| **结构化报告** | `get_timing_report` | 解析 `WNS`/`TNS`/`WHS`/Top-N 关键路径与流水线优化建议 |
| | `get_utilization_report` | 解析 `LUT`/`FF`/`BRAM`/`DSP`/`IO`/`BUFG` 数量与利用率 |
| | `get_drc_and_log_summary` | 去重汇总 `ERROR` / `CRITICAL WARNING` / DRC 告警及修复提示 |
| **实板与扩展** | `program_fpga` | 扫描 JTAG 器件 (`scan`) 或烧录 `.bit`（需显式 `confirm_hardware_write=True`） |
| | `read_uart_serial` | 列出串口或捕获开发板 UART 输出（基于 `pyserial`） |
| | `run_vivado_tcl` | 受控 Tcl 逃生舱（默认拦截 `exec` / `file delete` 等高危系统命令） |

同时提供 **4 个 MCP Resources**（`fpga://status`、`fpga://boards`、`fpga://project/current`、`fpga://jobs`）和 **3 个专家 Prompts**（`design_fpga_module`、`close_timing_violation`、`audit_rtl_and_xdc`）。

---

## 快速开始 (Quickstart)

### 1. 克隆并安装
```bash
git clone https://github.com/whuim030224/fpga-pilot.git
cd fpga-pilot
pip install -e ".[hardware,dev]"
```
*(若使用已有 `mcp`/`pydantic`/`starlette`/`uvicorn` 环境，也可执行 `pip install -e . --no-build-isolation --no-deps`。)*

### 2. 环境自检
```bash
python -m fpga_pilot doctor
```
- 本机已安装 AMD/Xilinx Vivado（支持 2018.1 ~ 2025.2+）：自动识别并切换到 `vivado` 后端（可通过 `FPGA_PILOT_VIVADO_PATH` 手动指定路径）。
- 暂未安装 Vivado：自动降级为 `mock` 后端，可零依赖体验全部 22 个 MCP 工具与 REST API。

### 3. 开启 Vivado GUI 实时联动（推荐体验“一镜到底”）
运行 `python -m fpga_pilot bridge-cmd` 获取一键命令。打开 Vivado GUI 后，在底部 **Tcl Console** 执行：
```tcl
source /path/to/fpga-pilot/tcl/vivado_bridge.tcl
```
看到 `[FPGA-Pilot] Vivado Tcl bridge listening on 127.0.0.1:9999` 即连接就绪。

### 4. 接入你的 AI 客户端（MCP + Skill）

#### Antigravity（推荐：一键插件包，随时开关/卸载）
参考 [plugin/README.md](plugin/README.md)，将 `plugin/` 与 `skills/fpga-vivado-copilot/` 合并复制到 `~/.gemini/config/plugins/fpga-pilot/` 即可同时启用 MCP Server 与 Skill。

#### Claude Code
```bash
claude mcp add fpga-pilot -e FPGA_PILOT_WORKSPACE=/path/to/workspace -- python -m fpga_pilot serve --transport stdio
```
并将 `skills/fpga-vivado-copilot/SKILL.md` 复制到项目的 `.claude/skills/fpga-vivado-copilot/`。

#### Cursor / 其他 MCP 客户端
直接参考 [configs/mcp_client_examples/claude_code_mcp.json](configs/mcp_client_examples/claude_code_mcp.json) 配置 stdio 服务，或启动 Streamable HTTP：
```bash
python -m fpga_pilot serve --transport streamable-http --host 127.0.0.1 --port 8766
```

### 5. 启动平台 REST API（供未来 Web 控制台使用）
```bash
python -m fpga_pilot api --host 127.0.0.1 --port 8765
```

---

## 自定义开发板档案 (Add Your Own Board)

在 [configs/boards/](configs/boards/) 新建一个 JSON 文件（参考 [alientek_navigator_7020.json](configs/boards/alientek_navigator_7020.json)），填入器件型号、系统时钟引脚、各 Bank VCCO 电压和引脚白名单，`fpga-pilot` 重启即自动加载并启用防烧板 XDC 校验。

---

## 运行测试 (Testing)

```bash
pytest -v
```

---

## 路线图 (Roadmap)

- [x] Vivado 常驻 Tcl TCP 桥接（GUI 实时联动 + Headless + Batch 兜底）
- [x] 快循环 `xvlog/xsim` + `iverilog` + `verilator` + 内置 RTL 静态 Linter
- [x] 内置 `.vcd` 波形解析与 ASCII 时序图工具（`inspect_waveform`）
- [x] 开发板引脚/Bank 电压安全护栏 + JTAG 烧录安全锁 + UART 串口监控
- [x] 平台级 Starlette REST API 底座
- [ ] Vivado IP Catalog & Zynq PS7 Block Design 专用工具集（`bd_*` / `ip_*`）
- [ ] CDC 跨时钟域审计、功耗报告解析与 ILA 在线逻辑分析仪抓数
- [ ] Web 可视化控制台前端（工程树、交互波形、时序/资源仪表盘）
- [ ] 多厂商后端扩展（Intel Quartus / 高云 Gowin / 安路 TangDynasty）

---

## License

[MIT](LICENSE)
