# ==============================================================================
# ALIENTEK Navigator V2 (ATK-DF7020P / xc7z020clg400-2) Official Schematic XDC
# Verified against ATK-DF7010P_7020P (2025/4/24) & ZYNQ-CORE Rev 1.0 + Excel
# ==============================================================================

# 50 MHz PL System Clock (Bank 34, VCCO=3.3V)
set_property -dict { PACKAGE_PIN U18 IOSTANDARD LVCMOS33 } [get_ports { sys_clk }]
create_clock -period 20.000 -name sys_clk [get_ports { sys_clk }]

# Active-low Reset & Mechanical Keys (Bank 35, VCCO=3.3V, 10K external pull-up)
set_property -dict { PACKAGE_PIN N16 IOSTANDARD LVCMOS33 } [get_ports { sys_rst_n }]
set_property -dict { PACKAGE_PIN L14 IOSTANDARD LVCMOS33 } [get_ports { key0_n }]
set_property -dict { PACKAGE_PIN K16 IOSTANDARD LVCMOS33 } [get_ports { key1_n }]

# Capacitive Touch Key TPAD / AR101 (Bank 35, VCCO=3.3V, active-high)
set_property -dict { PACKAGE_PIN F16 IOSTANDARD LVCMOS33 } [get_ports { touch_key }]

# 3x PL LEDs: Baseboard PL_LED0/PL_LED1 + Core Board Red PL_LED (Bank 35, VCCO=3.3V)
set_property -dict { PACKAGE_PIN H15 IOSTANDARD LVCMOS33 } [get_ports { led[0] }]
set_property -dict { PACKAGE_PIN L15 IOSTANDARD LVCMOS33 } [get_ports { led[1] }]
set_property -dict { PACKAGE_PIN J16 IOSTANDARD LVCMOS33 } [get_ports { core_led }]

# Buzzer BEEP via S8050 (Bank 35, VCCO=3.3V, active-high 50ms chirp)
set_property -dict { PACKAGE_PIN M14 IOSTANDARD LVCMOS33 } [get_ports { beep }]
