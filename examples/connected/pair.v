// SPDX-License-Identifier: Apache-2.0
// Two rank-one multipliers, one clock tree. No ports on the internal boundary.
module mul_pair(
    input wire clk, rst, in_valid,
    input wire [15:0] a, b,
    output wire out_valid,
    output wire [31:0] p
);
    wire [31:0] middle;
    wire middle_valid;

    mul16 first(.clk(clk), .rst(rst), .in_valid(in_valid), .a(a), .b(b),
                .out_valid(middle_valid), .p(middle));
    mul16 second(.clk(clk), .rst(rst), .in_valid(middle_valid),
                 .a(middle[15:0]), .b(middle[31:16]), .out_valid(out_valid), .p(p));
endmodule
