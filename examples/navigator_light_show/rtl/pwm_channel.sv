`timescale 1ns / 1ps

module pwm_channel (
    input  logic       clk,
    input  logic       rst_n,
    input  logic [7:0] pwm_cnt,
    input  logic [7:0] duty,
    output logic       pwm_out
);

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            pwm_out <= 1'b0;
        end else begin
            pwm_out <= (duty != 8'd0) && (pwm_cnt < duty);
        end
    end

endmodule
