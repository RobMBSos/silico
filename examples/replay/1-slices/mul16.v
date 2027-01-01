// Synthetic replay, proposal 1. Written by hand, not by a model.
// Two stages: three slices of the product, then their sum.
module mul16 (
    input  wire        clk,
    input  wire        rst,
    input  wire        in_valid,
    input  wire [15:0] a,
    input  wire [15:0] b,
    output reg         out_valid,
    output reg  [31:0] p
);
    reg        valid;
    reg [22:0] low, mid;
    reg [17:0] high;
    always @(posedge clk) begin
        valid     <= !rst && in_valid;
        out_valid <= !rst && valid;
        low       <= a * b[6:0];
        mid       <= a * b[13:7];
        high      <= a * b[15:14];
        p         <= low + (mid << 7) + (high << 14);
    end
endmodule
