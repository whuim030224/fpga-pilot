`timescale 1ns / 1ps

module tb_led_blink;

    logic       clk = 1'b0;
    logic       rst_n = 1'b0;
    logic       enable = 1'b0;
    logic [3:0] led;

    // 100 MHz clock (10ns period)
    always #5 clk = ~clk;

    led_blink #(
        .CLKS_PER_STEP(4),
        .LED_WIDTH(4)
    ) dut (
        .clk    (clk),
        .rst_n  (rst_n),
        .enable (enable),
        .led    (led)
    );

    initial begin
        $dumpfile("tb_led_blink.vcd");
        $dumpvars(0, tb_led_blink);

        // Hold reset
        repeat (3) @(posedge clk);
        if (led !== 4'b0001) begin
            $display("FAIL: Expected led=0001 during reset, got %b", led);
            $finish;
        end
        $display("PASS: Reset state verified (%b)", led);

        // Release reset and enable rotation
        rst_n  = 1'b1;
        enable = 1'b1;

        repeat (4) @(posedge clk);
        #1;
        if (led !== 4'b0010) begin
            $display("FAIL: Expected led=0010 after step 1, got %b", led);
            $finish;
        end
        $display("PASS: Step 1 rotation verified (%b)", led);

        repeat (4) @(posedge clk);
        #1;
        if (led !== 4'b0100) begin
            $display("FAIL: Expected led=0100 after step 2, got %b", led);
            $finish;
        end
        $display("PASS: Step 2 rotation verified (%b)", led);

        $display("PASS: All tb_led_blink checks succeeded.");
        $finish;
    end

endmodule
