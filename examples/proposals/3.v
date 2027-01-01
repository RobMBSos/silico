// SPDX-License-Identifier: Apache-2.0
//
// 16 x 16 unsigned multiplier, radix-8 Booth recoding with one register rank.
// Digits from -4 to 4 give only six rows. The price is a 3a adder and a wider
// row selector.
// Latency: 1 cycle.
//   cycle 0: 3a, recoding, row selection, first carry-save level (6 rows to 4)
//   output : two carry-save levels and the carry-propagate addition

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

    // Row for the digit -4*d[3] + 2*d[2] + d[1] + d[0]. A negative row is
    // inverted here and its missing +1 goes in a free place of the next row.
    function [17:0] booth_row;
        input [3:0]  d;
        input [15:0] m;
        input [17:0] m3;
        reg hi, odd, both, none;
        begin
            hi   = d[2] ^ d[3];
            odd  = d[1] ^ d[0];
            both = (d[1] ^ d[3]) & (d[0] ^ d[3]);
            none = ~odd & ~both;
            booth_row = (({18{~hi & odd}} & {2'b00, m})
                       | ({18{(hi & none) | (~hi & both)}} & {1'b0, m, 1'b0})
                       | ({18{hi & odd}} & m3)
                       | ({18{hi & both}} & {m, 2'b00}))
                      ^ {18{d[3]}};
        end
    endfunction

    // ---- cycle 0 ----
    wire [17:0] a3;
    triple hard_multiple (.a(a), .t(a3));

    // The sign of row k has weight -2^(3k+18). Writing -n as (not n) - 1 leaves
    // one constant for all rows, placed in the unused top columns of row 0.
    wire [31:0] r0 = {10'b1011011011, ~b[2], {3{b[2]}},
                      booth_row({b[2:0], 1'b0}, a, a3)};
    wire [31:0] r1 = {10'b0, ~b[5], booth_row(b[5:2], a, a3), 2'b0, b[2]};
    wire [31:0] r2 = {7'b0, ~b[8], booth_row(b[8:5], a, a3), 2'b0, b[5], 3'b0};
    wire [31:0] r3 = {4'b0, ~b[11], booth_row(b[11:8], a, a3), 2'b0, b[8], 6'b0};
    wire [31:0] r4 = {1'b0, ~b[14], booth_row(b[14:11], a, a3), 2'b0, b[11], 9'b0};
    // The last digit is b[15] + b[14], which is only 0, 1 or 2.
    wire [16:0] last = ({17{b[15] ^ b[14]}} & {1'b0, a})
                     | ({17{b[15] & b[14]}} & {a, 1'b0});
    wire [31:0] r5 = {last, 2'b0, b[14], 12'b0};

    wire [31:0] as = xor3(r0, r1, r2);
    wire [31:0] ac = maj3(r0, r1, r2);
    wire [31:0] bs = xor3(r3, r4, r5);
    wire [31:0] bc = maj3(r3, r4, r5);

    // Columns 1 to 5 hold at most two bits here: finish them now.
    wire [4:0] sum_5_1;
    wire       carry_6;
    assign {carry_6, sum_5_1} = as[5:1] + ac[5:1];

    // Only the columns that can change are stored.
    reg [5:0]   low_q;
    reg         carry_6_q;
    reg [24:6]  as_q, ac_q;
    reg [31:6]  bs_q;
    reg [31:10] bc_q;
    always @(posedge clk) begin
        low_q     <= {sum_5_1, as[0]};
        carry_6_q <= carry_6;
        as_q      <= as[24:6];
        ac_q      <= ac[24:6];
        bs_q      <= bs[31:6];
        bc_q      <= bc[31:10];
    end

    // ---- output ----
    wire [31:0] u0 = {7'b1011011, as_q, 6'b0};
    wire [31:0] u1 = {7'b0, ac_q, 6'b0};
    wire [31:0] u2 = {bs_q, 6'b0};
    wire [31:0] u3 = {bc_q, 10'b0};

    // Four rows to three.
    wire [31:0] s1 = xor3(u0, u1, u2);
    wire [31:0] c1 = maj3(u0, u1, u2) | {25'b0, carry_6_q, 6'b0};

    // Three rows to two. Columns 6 to 9 already hold only two bits.
    wire [31:0] s1h = {s1[31:10], 10'b0};
    wire [31:0] c1h = {c1[31:10], 10'b0};
    wire [31:0] s2 = xor3(s1h, c1h, u3);
    wire [31:0] c2 = maj3(s1h, c1h, u3);

    wire [25:0] high = {s2[31:10], s1[9:6]} + {c2[31:10], c1[9:6]};
    assign p = {high, low_q};

    reg live;
    always @(posedge clk)
        live <= rst ? 1'b0 : in_valid;
    assign out_valid = live;
endmodule
