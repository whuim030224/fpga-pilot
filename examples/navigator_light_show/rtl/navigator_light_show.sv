`timescale 1ns / 1ps

module navigator_light_show #(
    parameter int DEBOUNCE_CYCLES = 1_000_000, // 20 ms @ 50 MHz
    parameter int FRAME_TICK_BASE = 200_000,   // 4 ms per phase step -> ~1.02 s full cycle
    parameter int BEEP_CYCLES     = 2_500_000, // Crisp 50 ms feedback chirp @ 50 MHz
    parameter int PWM_DIV         = 40         // ~4.88 kHz flicker-free 8-bit PWM
) (
    input  logic       sys_clk,
    input  logic       sys_rst_n,
    input  logic       key0_n,     // PL_KEY0 (L14): cycle lighting mode
    input  logic       key1_n,     // PL_KEY1 (K16): cycle speed (medium/fast/slow)
    input  logic       touch_key,  // TPAD    (F16): capacitive touch mode switch
    output logic [1:0] led,        // PL_LED0 (H15), PL_LED1 (L15)
    output logic       core_led,   // Core board red PL_LED (J16)
    output logic       beep        // BEEP    (M14): short 50 ms feedback chirp
);

    localparam int FRAME_MAX = (FRAME_TICK_BASE * 2 > 1) ? (FRAME_TICK_BASE * 2) : 4;
    localparam int FRAME_W   = $clog2(FRAME_MAX + 1);
    localparam int BEEP_W    = (BEEP_CYCLES > 1) ? $clog2(BEEP_CYCLES + 1) : 1;
    localparam int PWMDIV_W  = (PWM_DIV > 1) ? $clog2(PWM_DIV + 1) : 1;

    // -------------------------------------------------------------------------
    // 1. Synchronized & Debounced Inputs
    // -------------------------------------------------------------------------
    logic key0_lvl, key0_pulse;
    logic key1_lvl, key1_pulse;
    logic touch_lvl, touch_pulse;

    input_sync_debounce #(
        .ACTIVE_LOW(1'b1),
        .DEBOUNCE_CYCLES(DEBOUNCE_CYCLES)
    ) u_deb_key0 (
        .clk(sys_clk), .rst_n(sys_rst_n), .raw_in(key0_n),
        .level_active(key0_lvl), .press_pulse(key0_pulse)
    );

    input_sync_debounce #(
        .ACTIVE_LOW(1'b1),
        .DEBOUNCE_CYCLES(DEBOUNCE_CYCLES)
    ) u_deb_key1 (
        .clk(sys_clk), .rst_n(sys_rst_n), .raw_in(key1_n),
        .level_active(key1_lvl), .press_pulse(key1_pulse)
    );

    input_sync_debounce #(
        .ACTIVE_LOW(1'b0),
        .DEBOUNCE_CYCLES(DEBOUNCE_CYCLES)
    ) u_deb_touch (
        .clk(sys_clk), .rst_n(sys_rst_n), .raw_in(touch_key),
        .level_active(touch_lvl), .press_pulse(touch_pulse)
    );

    // -------------------------------------------------------------------------
    // 2. Mode (0..3), Speed (0..2), and Short 50 ms Buzzer One-Shot FSM
    // -------------------------------------------------------------------------
    logic [1:0] mode_q;   // 0: Wave Breath, 1: Heartbeat, 2: Comet Chase, 3: SOS Morse
    logic [1:0] speed_q;  // 0: Medium, 1: Fast (2x), 2: Slow (0.5x)
    logic       mode_step;
    logic       speed_step;
    logic [BEEP_W-1:0] beep_cnt_q;

    assign mode_step  = key0_pulse | touch_pulse;
    assign speed_step = key1_pulse;

    always_ff @(posedge sys_clk) begin
        if (!sys_rst_n) begin
            mode_q     <= 2'd0;
            speed_q    <= 2'd0;
            beep_cnt_q <= '0;
        end else begin
            if (mode_step) begin
                mode_q <= mode_q + 2'd1;
            end
            if (speed_step) begin
                speed_q <= (speed_q == 2'd2) ? 2'd0 : (speed_q + 2'd1);
            end

            if (mode_step || speed_step) begin
                beep_cnt_q <= BEEP_W'(BEEP_CYCLES);
            end else if (beep_cnt_q != '0) begin
                beep_cnt_q <= beep_cnt_q - 1'b1;
            end
        end
    end

    assign beep = (beep_cnt_q != '0);

    // -------------------------------------------------------------------------
    // 3. Animation Phase Generator (Speed-Controlled) & PWM Timebase
    // -------------------------------------------------------------------------
    logic [FRAME_W-1:0] frame_cnt_q;
    logic [FRAME_W-1:0] frame_limit;
    logic [7:0]         phase_q;

    always_comb begin
        case (speed_q)
            2'd1:    frame_limit = FRAME_W'((FRAME_TICK_BASE > 2) ? (FRAME_TICK_BASE / 2) : 1);
            2'd2:    frame_limit = FRAME_W'(FRAME_TICK_BASE * 2);
            default: frame_limit = FRAME_W'(FRAME_TICK_BASE);
        endcase
    end

    always_ff @(posedge sys_clk) begin
        if (!sys_rst_n) begin
            frame_cnt_q <= '0;
            phase_q     <= 8'd0;
        end else if (frame_cnt_q >= frame_limit - 1'b1) begin
            frame_cnt_q <= '0;
            phase_q     <= phase_q + 8'd1;
        end else begin
            frame_cnt_q <= frame_cnt_q + 1'b1;
        end
    end

    logic [PWMDIV_W-1:0] pwm_div_q;
    logic [7:0]          pwm_cnt_q;

    always_ff @(posedge sys_clk) begin
        if (!sys_rst_n) begin
            pwm_div_q <= '0;
            pwm_cnt_q <= 8'd0;
        end else if (pwm_div_q >= PWMDIV_W'(PWM_DIV - 1)) begin
            pwm_div_q <= '0;
            pwm_cnt_q <= pwm_cnt_q + 8'd1;
        end else begin
            pwm_div_q <= pwm_div_q + 1'b1;
        end
    end

    // -------------------------------------------------------------------------
    // 4. 4-Mode Brightness Engine (with Gamma-Squared Smooth Breathing)
    // -------------------------------------------------------------------------
    function automatic logic [7:0] smooth_breath(input logic [7:0] p);
        logic [7:0] tri_v;
        logic [15:0] sq;
        tri_v = p[7] ? (~p[6:0] << 1) : (p[6:0] << 1);
        sq    = tri_v * tri_v;
        return sq[15:8];
    endfunction

    function automatic logic [7:0] heartbeat_curve(input logic [7:0] p);
        logic [7:0] val;
        if (p < 8'd16) begin
            val = {p[3:0], 4'hF};                      // Beat 1 fast rise
        end else if (p < 8'd40) begin
            val = 8'd255 - ((p - 8'd16) * 8'd10);      // Beat 1 decay
        end else if (p >= 8'd48 && p < 8'd64) begin
            val = {1'b0, p[3:0], 3'h7};                // Beat 2 rise (~half peak)
        end else if (p >= 8'd64 && p < 8'd96) begin
            val = 8'd128 - ((p - 8'd64) * 8'd4);       // Beat 2 decay
        end else begin
            val = 8'd6;                                // Gentle idle ember glow
        end
        return val;
    endfunction

    logic [7:0] duty0_c, duty1_c, duty2_c;
    logic [7:0] duty0_q, duty1_q, duty2_q;
    logic       sos_on;

    always_comb begin
        // International SOS Morse over 32 slots (phase_q[7:3]):
        // S: 0,2,4 | O: 7..9, 11..13, 15..17 | S: 20,22,24 | pause: 25..31
        case (phase_q[7:3])
            5'd0, 5'd2, 5'd4,
            5'd7, 5'd8, 5'd9,
            5'd11, 5'd12, 5'd13,
            5'd15, 5'd16, 5'd17,
            5'd20, 5'd22, 5'd24: sos_on = 1'b1;
            default:             sos_on = 1'b0;
        endcase

        duty0_c = 8'd0;
        duty1_c = 8'd0;
        duty2_c = 8'd0;

        case (mode_q)
            2'd0: begin
                // Mode 0: Phase-shifted 3-LED silky breathing wave
                duty0_c = smooth_breath(phase_q);
                duty1_c = smooth_breath(phase_q + 8'd85);
                duty2_c = smooth_breath(phase_q + 8'd170);
            end
            2'd1: begin
                // Mode 1: Heartbeat double-pulse
                duty0_c = heartbeat_curve(phase_q);
                duty1_c = heartbeat_curve(phase_q);
                duty2_c = heartbeat_curve(phase_q + 8'd12);
            end
            2'd2: begin
                // Mode 2: 3-LED comet chaser with glowing tail
                if (phase_q < 8'd85) begin
                    duty0_c = 8'd255;
                    duty1_c = 8'd20;
                    duty2_c = 8'd55;
                end else if (phase_q < 8'd170) begin
                    duty0_c = 8'd55;
                    duty1_c = 8'd255;
                    duty2_c = 8'd20;
                end else begin
                    duty0_c = 8'd20;
                    duty1_c = 8'd55;
                    duty2_c = 8'd255;
                end
            end
            default: begin
                // Mode 3: Synchronized SOS Morse beacon
                duty0_c = sos_on ? 8'd255 : 8'd0;
                duty1_c = sos_on ? 8'd255 : 8'd0;
                duty2_c = sos_on ? 8'd255 : 8'd0;
            end
        endcase
    end

    // Pipeline stage on duty values for crisp timing closure
    always_ff @(posedge sys_clk) begin
        if (!sys_rst_n) begin
            duty0_q <= 8'd0;
            duty1_q <= 8'd0;
            duty2_q <= 8'd0;
        end else begin
            duty0_q <= duty0_c;
            duty1_q <= duty1_c;
            duty2_q <= duty2_c;
        end
    end

    pwm_channel u_pwm_led0 (.clk(sys_clk), .rst_n(sys_rst_n), .pwm_cnt(pwm_cnt_q), .duty(duty0_q), .pwm_out(led[0]));
    pwm_channel u_pwm_led1 (.clk(sys_clk), .rst_n(sys_rst_n), .pwm_cnt(pwm_cnt_q), .duty(duty1_q), .pwm_out(led[1]));
    pwm_channel u_pwm_core (.clk(sys_clk), .rst_n(sys_rst_n), .pwm_cnt(pwm_cnt_q), .duty(duty2_q), .pwm_out(core_led));

endmodule
