`timescale 1ns / 1ps

module tb_navigator_light_show;

    logic       sys_clk   = 1'b0;
    logic       sys_rst_n = 1'b0;
    logic       key0_n    = 1'b1;
    logic       key1_n    = 1'b1;
    logic       touch_key = 1'b0;
    logic [1:0] led;
    logic       core_led;
    logic       beep;

    always #10 sys_clk = ~sys_clk; // 50 MHz

    navigator_light_show #(
        .DEBOUNCE_CYCLES(3),
        .FRAME_TICK_BASE(4),
        .BEEP_CYCLES(6),
        .PWM_DIV(1)
    ) dut (
        .sys_clk   (sys_clk),
        .sys_rst_n (sys_rst_n),
        .key0_n    (key0_n),
        .key1_n    (key1_n),
        .touch_key (touch_key),
        .led       (led),
        .core_led  (core_led),
        .beep      (beep)
    );

    task automatic press_key0();
        begin
            key0_n = 1'b0;
            repeat (6) @(posedge sys_clk);
            key0_n = 1'b1;
            repeat (6) @(posedge sys_clk);
        end
    endtask

    task automatic press_key1();
        begin
            key1_n = 1'b0;
            repeat (6) @(posedge sys_clk);
            key1_n = 1'b1;
            repeat (6) @(posedge sys_clk);
        end
    endtask

    task automatic tap_touch();
        begin
            touch_key = 1'b1;
            repeat (6) @(posedge sys_clk);
            touch_key = 1'b0;
            repeat (6) @(posedge sys_clk);
        end
    endtask

    int led0_high_cnt = 0;
    int core_high_cnt = 0;

    initial begin
        $dumpfile("tb_navigator_light_show.vcd");
        $dumpvars(0, tb_navigator_light_show);

        // 1. Reset check
        repeat (4) @(posedge sys_clk);
        if (dut.mode_q !== 2'd0 || dut.speed_q !== 2'd0 || beep !== 1'b0) begin
            $display("FAIL: Reset state mismatch mode=%0d speed=%0d beep=%b", dut.mode_q, dut.speed_q, beep);
            $finish;
        end
        $display("PASS: Reset verified (mode=0, speed=0, beep=0 silent)");

        sys_rst_n = 1'b1;
        repeat (4) @(posedge sys_clk);

        // 2. Glitch rejection test: 1-cycle bounce on key0_n must NOT trigger mode change or beep
        key0_n = 1'b0;
        @(posedge sys_clk);
        key0_n = 1'b1;
        repeat (6) @(posedge sys_clk);
        if (dut.mode_q !== 2'd0 || beep !== 1'b0) begin
            $display("FAIL: Debouncer failed to reject 1-cycle glitch!");
            $finish;
        end
        $display("PASS: Hardware debouncer rejected short key bounce glitch");

        // 3. Capacitive touch tap -> Mode 0 -> 1 + beep fires then auto-stops
        touch_key = 1'b1;
        repeat (6) @(posedge sys_clk);
        if (dut.mode_q !== 2'd1 || beep !== 1'b1) begin
            $display("FAIL: Touch tap expected mode=1 & beep=1, got mode=%0d beep=%b", dut.mode_q, beep);
            $finish;
        end
        touch_key = 1'b0;
        repeat (10) @(posedge sys_clk);
        if (beep !== 1'b0) begin
            $display("FAIL: Buzzer failed to auto-silence after one-shot window!");
            $finish;
        end
        $display("PASS: Capacitive touch switched mode 0->1 and 50ms chirp auto-stopped");

        // 4. PL_KEY0 cycles Mode 1 -> 2 -> 3 -> 0
        press_key0();
        if (dut.mode_q !== 2'd2) begin $display("FAIL: Expected mode=2"); $finish; end
        // Observe PWM output activity in Comet Chase mode
        for (int k = 0; k < 20; k++) begin
            @(posedge sys_clk);
            if (led[0])   led0_high_cnt++;
            if (core_led) core_high_cnt++;
        end
        if (led0_high_cnt == 0) begin
            $display("FAIL: Expected LED0 PWM activity in Mode 2");
            $finish;
        end
        $display("PASS: Mode 2 comet chase & PWM activity verified (led0_high=%0d)", led0_high_cnt);

        press_key0();
        if (dut.mode_q !== 2'd3) begin $display("FAIL: Expected mode=3 (SOS)"); $finish; end
        $display("PASS: Mode 3 (SOS Morse) entered cleanly");

        press_key0();
        if (dut.mode_q !== 2'd0) begin $display("FAIL: Expected wrap back to mode=0"); $finish; end
        $display("PASS: Mode wrap-around 3->0 verified");

        // 5. PL_KEY1 cycles Speed 0 -> 1 -> 2 -> 0
        press_key1();
        if (dut.speed_q !== 2'd1) begin $display("FAIL: Expected speed=1"); $finish; end
        press_key1();
        if (dut.speed_q !== 2'd2) begin $display("FAIL: Expected speed=2"); $finish; end
        press_key1();
        if (dut.speed_q !== 2'd0) begin $display("FAIL: Expected speed=0"); $finish; end
        $display("PASS: Speed selector 0->1->2->0 verified");

        $display("PASS: All tb_navigator_light_show assertions succeeded.");
        $finish;
    end

endmodule
