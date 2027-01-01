// SPDX-License-Identifier: Apache-2.0
//
// 16 x 16 unsigned multiplier, latency 1, all outputs directly from registers.
// Radix-8 Booth: six rows, a 3a adder, and an inversion in each row.
// Every column is compressed in order of arrival and the final adder is a
// prefix graph shaped for the resulting arrival times.

// Carry-save cells: x + y + z = 2 * c + s. The latest input goes to z.
module full (input wire x, y, z, output wire s, c);
    wire h = x ^ y;
    assign s = h ^ z;
    assign c = (x & y) | (h & z);
endmodule

module half (input wire x, y, output wire s, c);
    assign s = x ^ y;
    assign c = x & y;
endmodule

// x + y + 1
module plus1 (input wire x, y, output wire s, c);
    assign s = ~(x ^ y);
    assign c = x | y;
endmodule

// t = 3 * a as a + 2a. Neighbouring columns share a bit of a, so the carry
// terms of two columns reduce to one small gate each.
module triple (input wire [15:0] a, output wire [17:0] t);
    wire [16:0] x = {1'b0, a};
    wire [8:1] g, q;          // generate, pass of columns {2j, 2j-1}
    wire [17:1] c;            // carry into each column
    genvar j;
    generate
        for (j = 1; j <= 8; j = j + 1) begin : pair
            assign g[j] = x[2*j-1] & (x[2*j] | x[2*j-2]);
            assign q[j] = x[2*j-1] | (x[2*j] & x[2*j-2]);
            assign c[2*j] = (x[2*j-1] & x[2*j-2])
                          | ((x[2*j-1] | x[2*j-2]) & c[2*j-1]);
        end
    endgenerate
    wire g43 = g[4] | (q[4] & g[3]), q43 = q[4] & q[3];
    wire g65 = g[6] | (q[6] & g[5]), q65 = q[6] & q[5];
    wire g87 = g[8] | (q[8] & g[7]), q87 = q[8] & q[7];
    wire g75 = g[7] | (q[7] & g65), q75 = q[7] & q65;
    wire g85 = g87 | (q87 & g65), q85 = q87 & q65;
    assign c[1]  = 1'b0;
    assign c[3]  = g[1];
    assign c[5]  = g[2] | (q[2] & g[1]);
    assign c[7]  = g[3] | (q[3] & c[5]);
    assign c[9]  = g43 | (q43 & c[5]);
    assign c[11] = g[5] | (q[5] & c[9]);
    assign c[13] = g65 | (q65 & c[9]);
    assign c[15] = g75 | (q75 & c[9]);
    assign c[17] = g85 | (q85 & c[9]);
    assign t = {c[17], x[16:1] ^ x[15:0] ^ c[16:1], x[0]};
endmodule

module mul16 (
    input  wire        clk,
    input  wire        rst,
    input  wire        in_valid,
    input  wire [15:0] a,
    input  wire [15:0] b,
    output reg         out_valid,
    output reg  [31:0] p
);
    wire [17:0] a3;
    triple hard_multiple (.a(a), .t(a3));
    wire [15:0] nb = ~b;

    // Row for the digit -4*d[3] + 2*d[2] + d[1] + d[0]. Changes between
    // neighbouring bits give the size: x0 alone 1, x0 and x2 3, x1 alone 2,
    // and x2 alone 4. A negative row is inverted, b[3n+2] supplies its +1.
    function [17:0] row;
        input [3:0]  d;
        input [15:0] m;
        input [17:0] m3;
        reg x0, x1, x2;
        begin
            x0 = d[1] ^ d[0];
            x1 = d[2] ^ d[1];
            x2 = d[3] ^ d[2];
            row = (({18{x0 & ~x2}} & {2'b00, m})
                 | ({18{~x0 & x1}} & {1'b0, m, 1'b0})
                 | ({18{x0 & x2}} & m3)
                 | ({18{~x0 & ~x1 & x2}} & {m, 2'b00}))
                ^ {18{d[3]}};
        end
    endfunction

    // Row n has weight 8^n.
    wire [17:0] r0 = row({b[2:0], 1'b0}, a, a3);
    wire [17:0] r1 = row(b[5:2], a, a3);
    wire [17:0] r2 = row(b[8:5], a, a3);
    wire [17:0] r3 = row(b[11:8], a, a3);
    wire [17:0] r4 = row(b[14:11], a, a3);
    // The last digit is b[15] + b[14], which is only 0, 1 or 2.
    wire [16:0] r5 = ({17{b[15] ^ b[14]}} & {1'b0, a})
                   | ({17{b[15] & b[14]}} & {a, 1'b0});
    // The sign of row n is worth -s * 2^(3n+18) = (~s) * 2^(3n+18) - 2^(3n+18).
    // Row 0 absorbs its own correction as {~s, s, s, s} in columns 21 to 18. The
    // other corrections leave a one in columns 22, 23, 25, 26, 28, 29 and 31.

    // Column compression to at most two bits, earliest arrivals first.
    // column 3
    wire s3_0, c4_0;
    half u_s3_0 (b[5], r1[0], s3_0, c4_0);
    // column 4
    wire s4_1, c5_1;
    half u_s4_1 (c4_0, r0[4], s4_1, c5_1);
    // column 5
    wire s5_2, c6_2;
    half u_s5_2 (r0[5], r1[2], s5_2, c6_2);
    // column 6
    wire s6_3, s6_4, c7_3, c7_4;
    half u_s6_3 (b[8], r2[0], s6_3, c7_3);
    full u_s6_4 (s6_3, r1[3], r0[6], s6_4, c7_4);
    // column 7
    wire s7_5, s7_6, c8_5, c8_6;
    half u_s7_5 (c7_3, r1[4], s7_5, c8_5);
    full u_s7_6 (r2[1], r0[7], s7_5, s7_6, c8_6);
    // column 8
    wire s8_7, s8_8, c9_7, c9_8;
    half u_s8_7 (r1[5], r2[2], s8_7, c9_7);
    full u_s8_8 (c8_5, r0[8], s8_7, s8_8, c9_8);
    // column 9
    wire s9_9, s9_10, s9_11, c10_9, c10_10, c10_11;
    half u_s9_9 (b[11], r3[0], s9_9, c10_9);
    full u_s9_10 (s9_9, r2[3], r1[6], s9_10, c10_10);
    full u_s9_11 (r0[9], c9_7, s9_10, s9_11, c10_11);
    // column 10
    wire s10_12, s10_13, s10_14, c11_12, c11_13, c11_14;
    half u_s10_12 (c10_9, r2[4], s10_12, c11_12);
    full u_s10_13 (r3[1], r1[7], r0[10], s10_13, c11_13);
    full u_s10_14 (s10_12, c10_10, s10_13, s10_14, c11_14);
    // column 11
    wire s11_15, s11_16, s11_17, c12_15, c12_16, c12_17;
    half u_s11_15 (r2[5], r3[2], s11_15, c12_15);
    full u_s11_16 (c11_12, r1[8], r0[11], s11_16, c12_16);
    full u_s11_17 (s11_15, c11_13, s11_16, s11_17, c12_17);
    // column 12
    wire s12_18, s12_19, s12_20, s12_21, c13_18, c13_19, c13_20, c13_21;
    half u_s12_18 (b[14], r4[0], s12_18, c13_18);
    full u_s12_19 (s12_18, r3[3], r2[6], s12_19, c13_19);
    full u_s12_20 (r1[9], c12_15, r0[12], s12_20, c13_20);
    full u_s12_21 (s12_19, c12_16, s12_20, s12_21, c13_21);
    // column 13
    wire s13_22, s13_23, s13_24, s13_25, c14_22, c14_23, c14_24, c14_25;
    half u_s13_22 (c13_18, r3[4], s13_22, c14_22);
    full u_s13_23 (r4[1], r2[7], r1[10], s13_23, c14_23);
    full u_s13_24 (r0[13], s13_22, c13_19, s13_24, c14_24);
    full u_s13_25 (c13_20, s13_23, s13_24, s13_25, c14_25);
    // column 14
    wire s14_26, s14_27, s14_28, s14_29, c15_26, c15_27, c15_28, c15_29;
    half u_s14_26 (r3[5], r4[2], s14_26, c15_26);
    full u_s14_27 (c14_22, r2[8], r1[11], s14_27, c15_27);
    full u_s14_28 (s14_26, r0[14], c14_23, s14_28, c15_28);
    full u_s14_29 (c14_24, s14_27, s14_28, s14_29, c15_29);
    // column 15
    wire s15_30, s15_31, s15_32, s15_33, c16_30, c16_31, c16_32, c16_33;
    full u_s15_30 (r5[0], r4[3], r3[6], s15_30, c16_30);
    full u_s15_31 (r2[9], c15_26, r0[15], s15_31, c16_31);
    full u_s15_32 (r1[12], s15_30, c15_27, s15_32, c16_32);
    full u_s15_33 (s15_31, c15_28, s15_32, s15_33, c16_33);
    // column 16
    wire s16_34, s16_35, s16_36, s16_37, c17_34, c17_35, c17_36, c17_37;
    full u_s16_34 (r5[1], r4[4], r3[7], s16_34, c17_34);
    full u_s16_35 (r2[10], r1[13], r0[16], s16_35, c17_35);
    full u_s16_36 (c16_30, c16_31, s16_34, s16_36, c17_36);
    full u_s16_37 (s16_35, c16_32, s16_36, s16_37, c17_37);
    // column 17
    wire s17_38, s17_39, s17_40, s17_41, c18_38, c18_39, c18_40, c18_41;
    full u_s17_38 (r5[2], r4[5], r0[17], s17_38, c18_38);
    full u_s17_39 (r3[8], r2[11], r1[14], s17_39, c18_39);
    full u_s17_40 (c17_34, s17_38, c17_35, s17_40, c18_40);
    full u_s17_41 (s17_39, c17_36, s17_40, s17_41, c18_41);
    // column 18
    wire s18_42, s18_43, s18_44, s18_45, c19_42, c19_43, c19_44, c19_45;
    full u_s18_42 (b[2], r5[3], r4[6], s18_42, c19_42);
    full u_s18_43 (r3[9], r1[15], s18_42, s18_43, c19_43);
    full u_s18_44 (r2[12], c18_38, c18_39, s18_44, c19_44);
    full u_s18_45 (s18_43, c18_40, s18_44, s18_45, c19_45);
    // column 19
    wire s19_46, s19_47, s19_48, s19_49, c20_46, c20_47, c20_48, c20_49;
    full u_s19_46 (b[2], r5[4], r4[7], s19_46, c20_46);
    full u_s19_47 (r3[10], r2[13], c19_42, s19_47, c20_47);
    full u_s19_48 (s19_46, r1[16], c19_43, s19_48, c20_48);
    full u_s19_49 (s19_47, c19_44, s19_48, s19_49, c20_49);
    // column 20
    wire s20_50, s20_51, s20_52, s20_53, c21_50, c21_51, c21_52, c21_53;
    full u_s20_50 (b[2], r5[5], r1[17], s20_50, c21_50);
    full u_s20_51 (r4[8], r3[11], s20_50, s20_51, c21_51);
    full u_s20_52 (c20_46, r2[14], c20_47, s20_52, c21_52);
    full u_s20_53 (s20_51, c20_48, s20_52, s20_53, c21_53);
    // column 21
    wire s21_54, s21_55, s21_56, s21_57, c22_54, c22_55, c22_56, c22_57;
    full u_s21_54 (nb[2], nb[5], r5[6], s21_54, c22_54);
    full u_s21_55 (s21_54, r4[9], r2[15], s21_55, c22_55);
    full u_s21_56 (c21_50, r3[12], c21_51, s21_56, c22_56);
    full u_s21_57 (s21_55, c21_52, s21_56, s21_57, c22_57);
    // column 22
    wire s22_58, s22_59, s22_60, s22_61, c23_58, c23_59, c23_60, c23_61;
    assign s22_58 = ~r5[7];
    assign c23_58 = r5[7];
    full u_s22_59 (c22_54, s22_58, r4[10], s22_59, c23_59);
    full u_s22_60 (r3[13], r2[16], s22_59, s22_60, c23_60);
    full u_s22_61 (c22_55, c22_56, s22_60, s22_61, c23_61);
    // column 23
    wire s23_62, s23_63, s23_64, s23_65, c24_62, c24_63, c24_64, c24_65;
    assign s23_62 = ~r5[8];
    assign c24_62 = r5[8];
    full u_s23_63 (c23_58, s23_62, r2[17], s23_63, c24_63);
    full u_s23_64 (r4[11], s23_63, r3[14], s23_64, c24_64);
    full u_s23_65 (c23_59, c23_60, s23_64, s23_65, c24_65);
    // column 24
    wire s24_66, s24_67, s24_68, c25_66, c25_67, c25_68;
    full u_s24_66 (nb[8], r5[9], c24_62, s24_66, c25_66);
    full u_s24_67 (s24_66, r3[15], c24_63, s24_67, c25_67);
    full u_s24_68 (r4[12], c24_64, s24_67, s24_68, c25_68);
    // column 25
    wire s25_69, s25_70, s25_71, c26_69, c26_70, c26_71;
    assign s25_69 = ~r5[10];
    assign c26_69 = r5[10];
    full u_s25_70 (s25_69, c25_66, r4[13], s25_70, c26_70);
    full u_s25_71 (r3[16], s25_70, c25_67, s25_71, c26_71);
    // column 26
    wire s26_72, s26_73, s26_74, c27_72, c27_73, c27_74;
    assign s26_72 = ~r5[11];
    assign c27_72 = r5[11];
    full u_s26_73 (c26_69, s26_72, r3[17], s26_73, c27_73);
    full u_s26_74 (s26_73, r4[14], c26_70, s26_74, c27_74);
    // column 27
    wire s27_75, s27_76, c28_75, c28_76;
    full u_s27_75 (nb[11], r5[12], c27_72, s27_75, c28_75);
    full u_s27_76 (s27_75, r4[15], c27_73, s27_76, c28_76);
    // column 28
    wire s28_77, s28_78, c29_77, c29_78;
    plus1 u_s28_77 (r5[13], c28_75, s28_77, c29_77);
    full u_s28_78 (s28_77, r4[16], c28_76, s28_78, c29_78);
    // column 29
    wire s29_79, s29_80, c30_79, c30_80;
    assign s29_79 = ~r5[14];
    assign c30_79 = r5[14];
    full u_s29_80 (s29_79, c29_77, r4[17], s29_80, c30_80);
    // column 30
    wire s30_81, c31_81;
    full u_s30_81 (nb[14], r5[15], c30_79, s30_81, c31_81);
    // column 31
    wire s31_82;
    assign s31_82 = ~(r5[16]);

    // Per column: g generates, t passes a carry, h is the sum without carry.
    wire h0 = b[2] ^ r0[0]; wire g0_0 = b[2] & r0[0];
    wire h1 = r0[1]; wire t1_1 = r0[1];
    wire h2 = r0[2]; wire t2_2 = r0[2];
    wire h3 = s3_0 ^ r0[3]; wire g3_3 = s3_0 & r0[3]; wire t3_3 = s3_0 | r0[3];
    wire h4 = r1[1] ^ s4_1; wire g4_4 = r1[1] & s4_1; wire t4_4 = r1[1] | s4_1;
    wire h5 = c5_1 ^ s5_2; wire g5_5 = c5_1 & s5_2; wire t5_5 = c5_1 | s5_2;
    wire h6 = c6_2 ^ s6_4; wire g6_6 = c6_2 & s6_4; wire t6_6 = c6_2 | s6_4;
    wire h7 = c7_4 ^ s7_6; wire g7_7 = c7_4 & s7_6; wire t7_7 = c7_4 | s7_6;
    wire h8 = c8_6 ^ s8_8; wire g8_8 = c8_6 & s8_8; wire t8_8 = c8_6 | s8_8;
    wire h9 = c9_8 ^ s9_11; wire g9_9 = c9_8 & s9_11; wire t9_9 = c9_8 | s9_11;
    wire h10 = c10_11 ^ s10_14; wire g10_10 = c10_11 & s10_14; wire t10_10 = c10_11 | s10_14;
    wire h11 = c11_14 ^ s11_17; wire g11_11 = c11_14 & s11_17; wire t11_11 = c11_14 | s11_17;
    wire h12 = c12_17 ^ s12_21; wire g12_12 = c12_17 & s12_21; wire t12_12 = c12_17 | s12_21;
    wire h13 = c13_21 ^ s13_25; wire g13_13 = c13_21 & s13_25; wire t13_13 = c13_21 | s13_25;
    wire h14 = c14_25 ^ s14_29; wire g14_14 = c14_25 & s14_29; wire t14_14 = c14_25 | s14_29;
    wire h15 = c15_29 ^ s15_33; wire g15_15 = c15_29 & s15_33; wire t15_15 = c15_29 | s15_33;
    wire h16 = c16_33 ^ s16_37; wire g16_16 = c16_33 & s16_37; wire t16_16 = c16_33 | s16_37;
    wire h17 = c17_37 ^ s17_41; wire g17_17 = c17_37 & s17_41; wire t17_17 = c17_37 | s17_41;
    wire h18 = c18_41 ^ s18_45; wire g18_18 = c18_41 & s18_45; wire t18_18 = c18_41 | s18_45;
    wire h19 = c19_45 ^ s19_49; wire g19_19 = c19_45 & s19_49; wire t19_19 = c19_45 | s19_49;
    wire h20 = c20_49 ^ s20_53; wire g20_20 = c20_49 & s20_53; wire t20_20 = c20_49 | s20_53;
    wire h21 = c21_53 ^ s21_57; wire g21_21 = c21_53 & s21_57; wire t21_21 = c21_53 | s21_57;
    wire h22 = c22_57 ^ s22_61; wire g22_22 = c22_57 & s22_61; wire t22_22 = c22_57 | s22_61;
    wire h23 = c23_61 ^ s23_65; wire g23_23 = c23_61 & s23_65; wire t23_23 = c23_61 | s23_65;
    wire h24 = c24_65 ^ s24_68; wire g24_24 = c24_65 & s24_68; wire t24_24 = c24_65 | s24_68;
    wire h25 = s25_71 ^ c25_68; wire g25_25 = s25_71 & c25_68; wire t25_25 = s25_71 | c25_68;
    wire h26 = c26_71 ^ s26_74; wire g26_26 = c26_71 & s26_74; wire t26_26 = c26_71 | s26_74;
    wire h27 = c27_74 ^ s27_76; wire g27_27 = c27_74 & s27_76; wire t27_27 = c27_74 | s27_76;
    wire h28 = s28_78; wire t28_28 = s28_78;
    wire h29 = s29_80 ^ c29_78; wire g29_29 = s29_80 & c29_78; wire t29_29 = s29_80 | c29_78;
    wire h30 = s30_81 ^ c30_80; wire g30_30 = s30_81 & c30_80; wire t30_30 = s30_81 | c30_80;
    wire h31 = s31_82 ^ c31_81;
    // Prefix spans: gI_J is the carry out of columns J to I.
    wire g1_0 = (t1_1 & g0_0);
    wire g4_3 = g4_4 | (t4_4 & g3_3);
    wire t4_3 = t4_4 & t3_3;
    wire g10_9 = g10_10 | (t10_10 & g9_9);
    wire t10_9 = t10_10 & t9_9;
    wire g14_13 = g14_14 | (t14_14 & g13_13);
    wire t14_13 = t14_14 & t13_13;
    wire g16_15 = g16_16 | (t16_16 & g15_15);
    wire t16_15 = t16_16 & t15_15;
    wire g18_17 = g18_18 | (t18_18 & g17_17);
    wire t18_17 = t18_18 & t17_17;
    wire g19_18 = g19_19 | (t19_19 & g18_18);
    wire t19_18 = t19_19 & t18_18;
    wire g20_19 = g20_20 | (t20_20 & g19_19);
    wire t20_19 = t20_20 & t19_19;
    wire g21_20 = g21_21 | (t21_21 & g20_20);
    wire t21_20 = t21_21 & t20_20;
    wire g24_23 = g24_24 | (t24_24 & g23_23);
    wire t24_23 = t24_24 & t23_23;
    wire g26_25 = g26_26 | (t26_26 & g25_25);
    wire t26_25 = t26_26 & t25_25;
    wire g2_0 = (t2_2 & g1_0);
    wire g5_3 = g5_5 | (t5_5 & g4_3);
    wire t5_3 = t5_5 & t4_3;
    wire g11_9 = g11_11 | (t11_11 & g10_9);
    wire t11_9 = t11_11 & t10_9;
    wire g15_13 = g15_15 | (t15_15 & g14_13);
    wire t15_13 = t15_15 & t14_13;
    wire g19_17 = g19_18 | (t19_18 & g17_17);
    wire t19_17 = t19_18 & t17_17;
    wire g21_19 = g21_20 | (t21_20 & g19_19);
    wire t21_19 = t21_20 & t19_19;
    wire g22_20 = g22_22 | (t22_22 & g21_20);
    wire t22_20 = t22_22 & t21_20;
    wire g24_22 = g24_23 | (t24_23 & g22_22);
    wire t24_22 = t24_23 & t22_22;
    wire g27_25 = g27_27 | (t27_27 & g26_25);
    wire t27_25 = t27_27 & t26_25;
    wire g3_0 = g3_3 | (t3_3 & g2_0);
    wire g12_9 = g12_12 | (t12_12 & g11_9);
    wire t12_9 = t12_12 & t11_9;
    wire g18_15 = g18_17 | (t18_17 & g16_15);
    wire t18_15 = t18_17 & t16_15;
    wire g19_16 = g19_17 | (t19_17 & g16_16);
    wire t19_16 = t19_17 & t16_16;
    wire g24_21 = g24_22 | (t24_22 & g21_21);
    wire t24_21 = t24_22 & t21_21;
    wire g26_23 = g26_25 | (t26_25 & g24_23);
    wire t26_23 = t26_25 & t24_23;
    wire g28_25 = (t28_28 & g27_25);
    wire t28_25 = t28_28 & t27_25;
    wire g4_0 = g4_3 | (t4_3 & g2_0);
    wire g25_21 = g25_25 | (t25_25 & g24_21);
    wire t25_21 = t25_25 & t24_21;
    wire g29_25 = g29_29 | (t29_29 & g28_25);
    wire t29_25 = t29_29 & t28_25;
    wire g5_0 = g5_3 | (t5_3 & g2_0);
    wire g14_9 = g14_13 | (t14_13 & g12_9);
    wire t14_9 = t14_13 & t12_9;
    wire g22_17 = g22_20 | (t22_20 & g19_17);
    wire t22_17 = t22_20 & t19_17;
    wire g24_19 = g24_21 | (t24_21 & g20_19);
    wire t24_19 = t24_21 & t20_19;
    wire g25_20 = g25_21 | (t25_21 & g20_20);
    wire t25_20 = t25_21 & t20_20;
    wire g6_0 = g6_6 | (t6_6 & g5_0);
    wire g23_17 = g23_23 | (t23_23 & g22_17);
    wire t23_17 = t23_23 & t22_17;
    wire g26_20 = g26_23 | (t26_23 & g22_20);
    wire t26_20 = t26_23 & t22_20;
    wire g7_0 = g7_7 | (t7_7 & g6_0);
    wire g29_22 = g29_25 | (t29_25 & g24_22);
    wire t29_22 = t29_25 & t24_22;
    wire g8_0 = g8_8 | (t8_8 & g7_0);
    wire g27_19 = g27_25 | (t27_25 & g24_19);
    wire t27_19 = t27_25 & t24_19;
    wire g9_0 = g9_9 | (t9_9 & g8_0);
    wire g28_19 = g28_25 | (t28_25 & g24_19);
    wire t28_19 = t28_25 & t24_19;
    wire g10_0 = g10_9 | (t10_9 & g8_0);
    wire g29_19 = g29_22 | (t29_22 & g21_19);
    wire t29_19 = t29_22 & t21_19;
    wire g11_0 = g11_9 | (t11_9 & g8_0);
    wire g30_19 = g30_30 | (t30_30 & g29_19);
    wire t30_19 = t30_30 & t29_19;
    wire g12_0 = g12_9 | (t12_9 & g8_0);
    wire g13_0 = g13_13 | (t13_13 & g12_0);
    wire g14_0 = g14_9 | (t14_9 & g8_0);
    wire g15_0 = g15_13 | (t15_13 & g12_0);
    wire g16_0 = g16_15 | (t16_15 & g14_0);
    wire g17_0 = g17_17 | (t17_17 & g16_0);
    wire g18_0 = g18_15 | (t18_15 & g14_0);
    wire g19_0 = g19_16 | (t19_16 & g15_0);
    wire g20_0 = g20_19 | (t20_19 & g18_0);
    wire g21_0 = g21_19 | (t21_19 & g18_0);
    wire g22_0 = g22_17 | (t22_17 & g16_0);
    wire g23_0 = g23_17 | (t23_17 & g16_0);
    wire g24_0 = g24_19 | (t24_19 & g18_0);
    wire g25_0 = g25_20 | (t25_20 & g19_0);
    wire g26_0 = g26_20 | (t26_20 & g19_0);
    wire g27_0 = g27_19 | (t27_19 & g18_0);
    wire g28_0 = g28_19 | (t28_19 & g18_0);
    wire g29_0 = g29_19 | (t29_19 & g18_0);
    wire g30_0 = g30_19 | (t30_19 & g18_0);

    // The only register rank: all product bits and the valid bit.
    always @(posedge clk) begin
        out_valid <= ~rst & in_valid;
        p[0] <= h0;
        p[1] <= h1 ^ g0_0;
        p[2] <= h2 ^ g1_0;
        p[3] <= h3 ^ g2_0;
        p[4] <= h4 ^ g3_0;
        p[5] <= h5 ^ g4_0;
        p[6] <= h6 ^ g5_0;
        p[7] <= h7 ^ g6_0;
        p[8] <= h8 ^ g7_0;
        p[9] <= h9 ^ g8_0;
        p[10] <= h10 ^ g9_0;
        p[11] <= h11 ^ g10_0;
        p[12] <= h12 ^ g11_0;
        p[13] <= h13 ^ g12_0;
        p[14] <= h14 ^ g13_0;
        p[15] <= h15 ^ g14_0;
        p[16] <= h16 ^ g15_0;
        p[17] <= h17 ^ g16_0;
        p[18] <= h18 ^ g17_0;
        p[19] <= h19 ^ g18_0;
        p[20] <= h20 ^ g19_0;
        p[21] <= h21 ^ g20_0;
        p[22] <= h22 ^ g21_0;
        p[23] <= h23 ^ g22_0;
        p[24] <= h24 ^ g23_0;
        p[25] <= h25 ^ g24_0;
        p[26] <= h26 ^ g25_0;
        p[27] <= h27 ^ g26_0;
        p[28] <= h28 ^ g27_0;
        p[29] <= h29 ^ g28_0;
        p[30] <= h30 ^ g29_0;
        p[31] <= h31 ^ g30_0;
    end
endmodule
