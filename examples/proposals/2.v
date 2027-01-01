// SPDX-License-Identifier: Apache-2.0
//
// 16 x 16 unsigned multiplier, radix-4 Booth recoding in a short-cycle pipeline.
// Latency: 3 cycles.
//   cycle 0: recoding, row selection, first carry-save level (9 rows to 6)
//   cycle 1: two carry-save levels (6 rows to 3)
//   cycle 2: last carry-save level and the middle columns of the sum
//   output : carry-propagate addition of the top 17 columns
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

    // Row for the digit -2*d[2] + d[1] + d[0]. A negative row is inverted here
    // and its missing +1 is added in a free place of the next row.
    function [16:0] booth_row;
        input [2:0]  d;
        input [15:0] m;
        reg one, two;
        begin
            one = d[1] ^ d[0];
            two = (d[2] ^ d[1]) & ~one;
            booth_row = (({17{one}} & {1'b0, m}) | ({17{two}} & {m, 1'b0}))
                      ^ {17{d[2]}};
        end
    endfunction

    // ---- cycle 0 ----
    // The sign of row k has weight -2^(2k+17). Writing -n as (not n) - 1 leaves
    // one constant for all rows, placed in the unused top columns of row 0.
    wire [31:0] r0 = {12'b010101010101, ~b[1], b[1], b[1],
                      booth_row({b[1:0], 1'b0}, a)};
    wire [31:0] r1 = {12'b0, ~b[3], booth_row(b[3:1], a), 1'b0, b[1]};
    wire [31:0] r2 = {10'b0, ~b[5], booth_row(b[5:3], a), 1'b0, b[3], 2'b0};
    wire [31:0] r3 = {8'b0, ~b[7], booth_row(b[7:5], a), 1'b0, b[5], 4'b0};
    wire [31:0] r4 = {6'b0, ~b[9], booth_row(b[9:7], a), 1'b0, b[7], 6'b0};
    wire [31:0] r5 = {4'b0, ~b[11], booth_row(b[11:9], a), 1'b0, b[9], 8'b0};
    wire [31:0] r6 = {2'b0, ~b[13], booth_row(b[13:11], a), 1'b0, b[11], 10'b0};
    wire [31:0] r7 = {~b[15], booth_row(b[15:13], a), 1'b0, b[13], 12'b0};
    wire [31:0] r8 = {{16{b[15]}} & a, 1'b0, b[15], 14'b0};

    wire [31:0] as = xor3(r0, r1, r2);
    wire [31:0] ac = maj3(r0, r1, r2);
    wire [31:0] bs = xor3(r3, r4, r5);
    wire [31:0] bc = maj3(r3, r4, r5);
    wire [31:0] cs = xor3(r6, r7, r8);
    wire [31:0] cc = maj3(r6, r7, r8);

    // Only the columns that can change are stored.
    reg [21:0]  as_q;
    reg [21:1]  ac_q;
    reg [27:4]  bs_q;
    reg [26:7]  bc_q;
    reg [31:10] cs_q;
    reg [31:13] cc_q;
    always @(posedge clk) begin
        as_q <= as[21:0];
        ac_q <= ac[21:1];
        bs_q <= bs[27:4];
        bc_q <= bc[26:7];
        cs_q <= cs[31:10];
        cc_q <= cc[31:13];
    end

    // ---- cycle 1 ----
    wire [2:0] sum_3_1;
    wire       carry_4;
    assign {carry_4, sum_3_1} = as_q[3:1] + ac_q[3:1];

    wire [31:0] u0 = {10'b0101010101, as_q[21:4], 4'b0};
    wire [31:0] u1 = {10'b0, ac_q[21:4], 4'b0};
    wire [31:0] u2 = {4'b0, bs_q, 4'b0};
    wire [31:0] u3 = {5'b0, bc_q, 7'b0};
    wire [31:0] u4 = {cs_q, 10'b0};
    wire [31:0] u5 = {cc_q, 13'b0};

    // Six rows to four.
    wire [31:0] s1 = xor3(u0, u1, u2);
    wire [31:0] c1 = maj3(u0, u1, u2) | {27'b0, carry_4, 4'b0};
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

    reg [6:0]   low_q;
    reg [31:7]  s3_q, c3_q;
    reg [31:11] c2_q;
    always @(posedge clk) begin
        low_q <= {sum_6_4, sum_3_1, as_q[0]};
        s3_q  <= s3[31:7];
        c3_q  <= c3[31:7];
        c2_q  <= c2[31:11];
    end

    // ---- cycle 2 ----
    wire [3:0] sum_10_7;
    wire       carry_11;
    assign {carry_11, sum_10_7} = s3_q[10:7] + c3_q[10:7];

    // Three rows to two, columns 11 and up.
    wire [31:0] v0 = {s3_q[31:11], 11'b0};
    wire [31:0] v1 = {c3_q[31:11], 11'b0};
    wire [31:0] v2 = {c2_q, 11'b0};
    wire [31:0] s4 = xor3(v0, v1, v2);
    wire [31:0] c4 = maj3(v0, v1, v2) | {20'b0, carry_11, 11'b0};

    wire [3:0] sum_14_11;
    wire       carry_15;
    assign {carry_15, sum_14_11} = s4[14:11] + c4[14:11];

    reg [14:0]  done_q;
    reg [31:15] s4_q, c4_q;
    reg         carry_15_q;
    always @(posedge clk) begin
        done_q     <= {sum_14_11, sum_10_7, low_q};
        s4_q       <= s4[31:15];
        c4_q       <= c4[31:15];
        carry_15_q <= carry_15;
    end

    // ---- output ----
    // The extra low column turns the stored carry into the adder's carry input.
    wire [17:0] high = {s4_q, 1'b1} + {c4_q, carry_15_q};
    assign p = {high[17:1], done_q};

    reg [2:0] live;
    always @(posedge clk)
        live <= rst ? 3'b0 : {live[1:0], in_valid};
    assign out_valid = live[2];
endmodule
