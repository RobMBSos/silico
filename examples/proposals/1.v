// SPDX-License-Identifier: Apache-2.0
//
// 16 x 16 unsigned multiplier, plain radix-4 digits with a precomputed 3a.
// Each pair of multiplier bits selects 0, a, 2a or 3a, so there are eight
// non-negative rows, no sign handling and no conditional inversion.
// Latency: 2 cycles.
//   cycle 0: 3a, row selection, first carry-save level (8 rows to 6)
//   cycle 1: three carry-save levels (6 rows to 2), low columns finished
//   output : carry-propagate addition of the upper columns

// t = 3 * a. Adding a to 2a pairs neighbouring bits of the same number, so the
// generate and propagate terms of two columns reduce to one small gate each.
module triple (
    input  wire [15:0] a,
    output wire [17:0] t
);
    wire [16:0] x = {1'b0, a};
    wire [8:1] g, q;        // generate, propagate of columns {2j, 2j-1}
    wire [17:1] c;          // c[k] is the carry into column k

    genvar j;
    generate
        for (j = 1; j <= 8; j = j + 1) begin : pair
            assign g[j] = x[2*j-1] & (x[2*j] | x[2*j-2]);
            assign q[j] = x[2*j-1] | (x[2*j] & x[2*j-2]);
            assign c[2*j] = (x[2*j-1] & x[2*j-2])
                          | ((x[2*j-1] | x[2*j-2]) & c[2*j-1]);
        end
    endgenerate

    // Parallel prefix over the eight pairs.
    wire g43 = g[4] | (q[4] & g[3]);
    wire q43 = q[4] & q[3];
    wire g65 = g[6] | (q[6] & g[5]);
    wire q65 = q[6] & q[5];
    wire g87 = g[8] | (q[8] & g[7]);
    wire q87 = q[8] & q[7];
    assign c[1]  = 1'b0;
    assign c[3]  = g[1];
    assign c[5]  = g[2] | (q[2] & g[1]);
    assign c[7]  = g[3] | (q[3] & c[5]);
    assign c[9]  = g43 | (q43 & c[5]);
    assign c[11] = g[5] | (q[5] & c[9]);
    assign c[13] = g65 | (q65 & c[9]);
    assign c[15] = (g[7] | (q[7] & g65)) | (q[7] & q65 & c[9]);
    assign c[17] = (g87 | (q87 & g65)) | (q87 & q65 & c[9]);

    assign t = {c[17], x[16:1] ^ x[15:0] ^ c[16:1], x[0]};
endmodule

module mul16 (
    input  wire        clk,
    input  wire        rst,
    input  wire        in_valid,
    input  wire [15:0] a,
    input  wire [15:0] b,
    output wire        out_valid,
    output wire [31:0] p
);
    // Carry-save addition: x + y + z = xor3 + maj3 (modulo 2^32).
    function [31:0] xor3;
        input [31:0] x, y, z;
        xor3 = x ^ y ^ z;
    endfunction

    function [31:0] maj3;
        input [31:0] x, y, z;
        reg [31:0] m;
        begin
            m = (x & y) | (z & (x ^ y));
            maj3 = {m[30:0], 1'b0};
        end
    endfunction

    // digit * a, for a digit from 0 to 3.
    function [17:0] multiple;
        input [1:0]  digit;
        input [15:0] one;
        input [17:0] three;
        multiple = ({18{digit == 2'b01}} & {2'b00, one})
                 | ({18{digit == 2'b10}} & {1'b0, one, 1'b0})
                 | ({18{digit == 2'b11}} & three);
    endfunction

    // ---- cycle 0 ----
    wire [17:0] a3;
    triple hard_multiple (.a(a), .t(a3));

    wire [31:0] r0 = {14'b0, multiple(b[1:0], a, a3)};
    wire [31:0] r1 = {12'b0, multiple(b[3:2], a, a3), 2'b0};
    wire [31:0] r2 = {10'b0, multiple(b[5:4], a, a3), 4'b0};
    wire [31:0] r3 = {8'b0, multiple(b[7:6], a, a3), 6'b0};
    wire [31:0] r4 = {6'b0, multiple(b[9:8], a, a3), 8'b0};
    wire [31:0] r5 = {4'b0, multiple(b[11:10], a, a3), 10'b0};

    wire [31:0] as = xor3(r0, r1, r2);
    wire [31:0] ac = maj3(r0, r1, r2);
    wire [31:0] bs = xor3(r3, r4, r5);
    wire [31:0] bc = maj3(r3, r4, r5);

    // Columns 3 to 5 hold only two bits here: finish them now.
    wire [2:0] sum_5_3;
    wire       carry_6;
    assign {carry_6, sum_5_3} = as[5:3] + ac[5:3];

    reg [5:0]  low_q;
    reg        carry_6_q;
    reg [21:6] as_q;
    reg [20:6] ac_q;
    reg [27:6] bs_q;
    reg [26:9] bc_q;
    reg [17:0] r6_q, r7_q;
    always @(posedge clk) begin
        low_q     <= {sum_5_3, as[2:0]};
        carry_6_q <= carry_6;
        as_q      <= as[21:6];
        ac_q      <= ac[20:6];
        bs_q      <= bs[27:6];
        bc_q      <= bc[26:9];
        r6_q      <= multiple(b[13:12], a, a3);
        r7_q      <= multiple(b[15:14], a, a3);
    end

    // ---- cycle 1 ----
    wire [31:0] u0 = {10'b0, as_q, 6'b0};
    wire [31:0] u1 = {11'b0, ac_q, 6'b0};
    wire [31:0] u2 = {4'b0, bs_q, 6'b0};
    wire [31:0] u3 = {5'b0, bc_q, 9'b0};
    wire [31:0] u4 = {2'b0, r6_q, 12'b0};
    wire [31:0] u5 = {r7_q, 14'b0};

    // Six rows to four. The carry of the finished columns uses an empty place.
    wire [31:0] s1 = xor3(u0, u1, u2);
    wire [31:0] c1 = maj3(u0, u1, u2) | {25'b0, carry_6_q, 6'b0};
    wire [31:0] s2 = xor3(u3, u4, u5);
    wire [31:0] c2 = maj3(u3, u4, u5);

    wire [2:0] sum_8_6;
    wire       carry_9;
    assign {carry_9, sum_8_6} = s1[8:6] + c1[8:6];

    // Four rows to three, columns 9 and up.
    wire [31:0] s1h = {s1[31:9], 9'b0};
    wire [31:0] c1h = {c1[31:9], 9'b0};
    wire [31:0] s3 = xor3(s1h, c1h, s2);
    wire [31:0] c3 = maj3(s1h, c1h, s2) | {22'b0, carry_9, 9'b0};

    wire [3:0] sum_12_9;
    wire       carry_13;
    assign {carry_13, sum_12_9} = s3[12:9] + c3[12:9];

    // Three rows to two, columns 13 and up.
    wire [31:0] s3h = {s3[31:13], 13'b0};
    wire [31:0] c3h = {c3[31:13], 13'b0};
    wire [31:0] s4 = xor3(s3h, c3h, c2);
    wire [31:0] c4 = maj3(s3h, c3h, c2) | {18'b0, carry_13, 13'b0};

    reg [12:0]  done_q;
    reg [31:13] s4_q, c4_q;
    always @(posedge clk) begin
        done_q <= {sum_12_9, sum_8_6, low_q};
        s4_q   <= s4[31:13];
        c4_q   <= c4[31:13];
    end

    // ---- output ----
    wire [18:0] high = s4_q + c4_q;
    assign p = {high, done_q};

    reg [1:0] live;
    always @(posedge clk)
        live <= rst ? 2'b0 : {live[0], in_valid};
    assign out_valid = live[1];
endmodule
