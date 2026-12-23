`timescale 1ns / 1ps

module input_sync_debounce #(
    parameter bit ACTIVE_LOW      = 1'b1,
    parameter int DEBOUNCE_CYCLES = 1_000_000
) (
    input  logic clk,
    input  logic rst_n,
    input  logic raw_in,
    output logic level_active,
    output logic press_pulse
);

    localparam int CNT_W = (DEBOUNCE_CYCLES > 1) ? $clog2(DEBOUNCE_CYCLES + 1) : 1;

    // 2-FF synchronizer to eliminate metastability on async external buttons/touch
    logic sync0_q, sync1_q;
    logic active_sync;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            sync0_q <= ACTIVE_LOW;
            sync1_q <= ACTIVE_LOW;
        end else begin
            sync0_q <= raw_in;
            sync1_q <= sync0_q;
        end
    end

    assign active_sync = ACTIVE_LOW ? ~sync1_q : sync1_q;

    // Hardware debounce counter + single-cycle rising-edge detector
    logic [CNT_W-1:0] cnt_q;
    logic             stable_q;
    logic             stable_prev_q;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q         <= '0;
            stable_q      <= 1'b0;
            stable_prev_q <= 1'b0;
        end else begin
            stable_prev_q <= stable_q;
            if (active_sync == stable_q) begin
                cnt_q <= '0;
            end else if (cnt_q >= CNT_W'(DEBOUNCE_CYCLES - 1)) begin
                cnt_q    <= '0;
                stable_q <= active_sync;
            end else begin
                cnt_q <= cnt_q + 1'b1;
            end
        end
    end

    assign level_active = stable_q;
    assign press_pulse  = stable_q & ~stable_prev_q;

endmodule
