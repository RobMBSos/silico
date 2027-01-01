// Baseline: let the synthesis tool build the multiplier, register the result.
module mul16 (
    input  wire        clk,
    input  wire        rst,
    input  wire        in_valid,
    input  wire [15:0] a,
    input  wire [15:0] b,
    output reg         out_valid,
    output reg  [31:0] p
);
    always @(posedge clk) begin
        out_valid <= rst ? 1'b0 : in_valid;
        p <= a * b;
    end
endmodule
