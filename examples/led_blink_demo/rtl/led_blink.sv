`timescale 1ns / 1ps

module led_blink #(
    parameter int CLKS_PER_STEP = 50_000_000,
    parameter int LED_WIDTH     = 4
) (
    input  logic                 clk,
    input  logic                 rst_n,
    input  logic                 enable,
    output logic [LED_WIDTH-1:0] led
);

    localparam int CNT_W = (CLKS_PER_STEP > 1) ? $clog2(CLKS_PER_STEP) : 1;

    logic [CNT_W-1:0]     cnt_q;
    logic [LED_WIDTH-1:0] led_q;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0;
            led_q <= {{(LED_WIDTH-1){1'b0}}, 1'b1};
        end else if (enable) begin
            if (cnt_q == CNT_W'(CLKS_PER_STEP - 1)) begin
                cnt_q <= '0;
                led_q <= {led_q[LED_WIDTH-2:0], led_q[LED_WIDTH-1]};
            end else begin
                cnt_q <= cnt_q + 1'b1;
            end
        end
    end

    assign led = led_q;

endmodule
