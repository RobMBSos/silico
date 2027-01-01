// SPDX-License-Identifier: Apache-2.0
//
// 16 x 16 unsigned multiplier, radix-4 digits limited to -1, 0, 1 and 2.
// A digit of 3 becomes -1 with a carry into the next digit. A fast carry chain
// over the eight digits replaces both the 3a adder and the inverting XOR of
// every row bit: each row bit is a three-way AND-OR of a, 2a and (not a).
// Latency: 2 cycles.
//   cycle 0: recoding, row selection, first carry-save level (9 rows to 6)
//   cycle 1: three carry-save levels (6 rows to 2), low columns finished
//   output : carry-propagate addition of the upper columns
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

    // ---- cycle 0 ----
    // Carry into each digit: digit k passes a carry on when 2h + l + carry > 2.
    wire [7:0] h = {b[15], b[13], b[11], b[9], b[7], b[5], b[3], b[1]};
    wire [7:0] l = {b[14], b[12], b[10], b[8], b[6], b[4], b[2], b[0]};
    wire [7:0] g = h & l;
    wire [8:0] k;
    wire g32 = g[3] | (h[3] & g[2]);
    wire g54 = g[5] | (h[5] & g[4]);
    wire h54 = h[5] & h[4];
    wire g76 = g[7] | (h[7] & g[6]);
    wire h76 = h[7] & h[6];
    assign k[0] = 1'b0;
    assign k[1] = g[0];
    assign k[2] = g[1] | (h[1] & g[0]);
    assign k[3] = g[2] | (h[2] & k[2]);
    assign k[4] = g32 | (h[3] & h[2] & k[2]);
    assign k[5] = g[4] | (h[4] & k[4]);
    assign k[6] = g54 | (h54 & k[4]);
    assign k[7] = (g[6] | (h[6] & g54)) | (h[6] & h54 & k[4]);
    assign k[8] = (g76 | (h76 & g54)) | (h76 & h54 & k[4]);

    // Digit selects.
    wire [7:0] odd   = l ^ k[7:0];
    wire [7:0] one   = ~h & odd;
    wire [7:0] minus = h & odd;
    wire [7:0] two   = (h & ~l & ~k[7:0]) | (~h & l & k[7:0]);

    // Low 16 bits of a row. The +1 of a negative row goes in the next row.
    function [15:0] row_bits;
        input        plus_one, plus_two, minus_one;
        input [15:0] m;
        row_bits = ({16{plus_one}} & m)
                 | ({16{plus_two}} & {m[14:0], 1'b0})
                 | ({16{minus_one}} & ~m);
    endfunction

    // The part of a row above bit 15 is +1, 0 or -1. Two bits store it plus
    // one, so that every row stays non-negative; a constant removes the excess.
    function [17:0] row;
        input        plus_one, plus_two, minus_one;
        input [15:0] m;
        reg over;
        begin
            over = plus_two & m[15];
            row = {over, ~(over | minus_one),
                   row_bits(plus_one, plus_two, minus_one, m)};
        end
    endfunction

    // Row 0 keeps its own sign bits and carries the constant for all rows.
    wire [31:0] r0 = {13'b1010101010101,
                      ~minus[0], minus[0], minus[0] | (two[0] & a[15]),
                      row_bits(one[0], two[0], minus[0], a)};
    wire [31:0] r1 = {12'b0, row(one[1], two[1], minus[1], a), 1'b0, minus[0]};
    wire [31:0] r2 = {10'b0, row(one[2], two[2], minus[2], a), 1'b0, minus[1], 2'b0};
    wire [31:0] r3 = {8'b0, row(one[3], two[3], minus[3], a), 1'b0, minus[2], 4'b0};
    wire [31:0] r4 = {6'b0, row(one[4], two[4], minus[4], a), 1'b0, minus[3], 6'b0};
    wire [31:0] r5 = {4'b0, row(one[5], two[5], minus[5], a), 1'b0, minus[4], 8'b0};
    wire [31:0] r6 = {2'b0, row(one[6], two[6], minus[6], a), 1'b0, minus[5], 10'b0};
    wire [31:0] r7 = {row(one[7], two[7], minus[7], a), 1'b0, minus[6], 12'b0};
    wire [31:0] r8 = {{16{k[8]}} & a, 1'b0, minus[7], 14'b0};

    wire [31:0] as = xor3(r0, r1, r2);
    wire [31:0] ac = maj3(r0, r1, r2);
    wire [31:0] bs = xor3(r3, r4, r5);
    wire [31:0] bc = maj3(r3, r4, r5);
    wire [31:0] cs = xor3(r6, r7, r8);
    wire [31:0] cc = maj3(r6, r7, r8);

    // Columns 1 to 3 hold at most two bits here: finish them now.
    wire [2:0] sum_3_1;
    wire       carry_4;
    assign {carry_4, sum_3_1} = as[3:1] + ac[3:1];

    // Only the columns that can change are stored.
    reg [3:0]   low_q;
    reg         carry_4_q;
    reg [21:4]  as_q;
    reg [22:4]  ac_q;
    reg [27:4]  bs_q;
    reg [26:7]  bc_q;
    reg [31:10] cs_q;
    reg [31:13] cc_q;
    always @(posedge clk) begin
        low_q     <= {sum_3_1, as[0]};
        carry_4_q <= carry_4;
        as_q      <= as[21:4];
        ac_q      <= ac[22:4];
        bs_q      <= bs[27:4];
        bc_q      <= bc[26:7];
        cs_q      <= cs[31:10];
        cc_q      <= cc[31:13];
    end

    // ---- cycle 1 ----
    wire [31:0] u0 = {10'b1010101010, as_q, 4'b0};
    wire [31:0] u1 = {9'b0, ac_q, 4'b0};
    wire [31:0] u2 = {4'b0, bs_q, 4'b0};
    wire [31:0] u3 = {5'b0, bc_q, 7'b0};
    wire [31:0] u4 = {cs_q, 10'b0};
    wire [31:0] u5 = {cc_q, 13'b0};

    // Six rows to four. The carry of the finished columns uses an empty place.
    wire [31:0] s1 = xor3(u0, u1, u2);
    wire [31:0] c1 = maj3(u0, u1, u2) | {27'b0, carry_4_q, 4'b0};
    wire [31:0] s2 = xor3(u3, u4, u5);
    wire [31:0] c2 = maj3(u3, u4, u5);

    wire [2:0] sum_6_4;
    wire       carry_7;
    assign {carry_7, sum_6_4} = s1[6:4] + c1[6:4];

    // Four rows to three, columns 7 and up.
    wire [31:0] s1h = {s1[31:7], 7'b0};
    wire [31:0] c1h = {c1[31:7], 7'b0};
    wire [31:0] s3 = xor3(s1h, c1h, s2);
    wire [31:0] c3 = maj3(s1h, c1h, s2) | {24'b0, carry_7, 7'b0};

    wire [3:0] sum_10_7;
    wire       carry_11;
    assign {carry_11, sum_10_7} = s3[10:7] + c3[10:7];

    // Three rows to two, columns 11 and up.
    wire [31:0] s3h = {s3[31:11], 11'b0};
    wire [31:0] c3h = {c3[31:11], 11'b0};
    wire [31:0] s4 = xor3(s3h, c3h, c2);
    wire [31:0] c4 = maj3(s3h, c3h, c2) | {20'b0, carry_11, 11'b0};

    reg [10:0]  done_q;
    reg [31:11] s4_q, c4_q;
    always @(posedge clk) begin
        done_q <= {sum_10_7, sum_6_4, low_q};
        s4_q   <= s4[31:11];
        c4_q   <= c4[31:11];
    end

    // ---- output ----
    wire [20:0] high = s4_q + c4_q;
    assign p = {high, done_q};

    reg [1:0] live;
    always @(posedge clk)
        live <= rst ? 2'b0 : {live[0], in_valid};
    assign out_valid = live[1];
endmodule
