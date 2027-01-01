// SPDX-License-Identifier: Apache-2.0
//
// 16 x 16 unsigned multiplier, latency 1, all outputs directly from registers.
// Radix-4 digits 0 to 3 with a complete 3a adder: eight non-negative rows, so
// there is no Booth recoding, row inversion, sign bit or correction.
// Column compression in order of arrival, then a shaped prefix adder.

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

    // digit * a for a digit from 0 to 3. Bits 0 and 1 are small enough to do directly.
    function [17:0] row;
        input [1:0]  d;
        input [15:0] m;
        input [17:0] m3;
        reg s1, s2, s3;
        begin
            s1 = ~d[1] & d[0];
            s2 = d[1] & ~d[0];
            s3 = d[1] & d[0];
            row = ({18{s1}} & {2'b00, m})
                | ({18{s2}} & {1'b0, m, 1'b0})
                | ({18{s3}} & m3);
            row[0] = d[0] & m[0];
            row[1] = (d[0] & m[1]) ^ (d[1] & m[0]);
        end
    endfunction

    // Row n has weight 4^n.
    wire [17:0] r0 = row(b[1:0], a, a3);
    wire [17:0] r1 = row(b[3:2], a, a3);
    wire [17:0] r2 = row(b[5:4], a, a3);
    wire [17:0] r3 = row(b[7:6], a, a3);
    wire [17:0] r4 = row(b[9:8], a, a3);
    wire [17:0] r5 = row(b[11:10], a, a3);
    wire [17:0] r6 = row(b[13:12], a, a3);
    wire [17:0] r7 = row(b[15:14], a, a3);

    // Column compression to at most two bits, earliest arrivals first.
    // column 4
    wire s4_0, c5_0;
    half u_s4_0 (r2[0], r1[2], s4_0, c5_0);
    // column 5
    wire s5_1, c6_1;
    full u_s5_1 (r2[1], r1[3], c5_0, s5_1, c6_1);
    // column 6
    wire s6_2, s6_3, c7_2, c7_3;
    half u_s6_2 (r3[0], r2[2], s6_2, c7_2);
    full u_s6_3 (r1[4], r0[6], s6_2, s6_3, c7_3);
    // column 7
    wire s7_4, s7_5, c8_4, c8_5;
    full u_s7_4 (r3[1], r2[3], c7_2, s7_4, c8_4);
    full u_s7_5 (r1[5], r0[7], s7_4, s7_5, c8_5);
    // column 8
    wire s8_6, s8_7, s8_8, c9_6, c9_7, c9_8;
    half u_s8_6 (r4[0], r3[2], s8_6, c9_6);
    full u_s8_7 (r2[4], r1[6], s8_6, s8_7, c9_7);
    full u_s8_8 (r0[8], c8_4, s8_7, s8_8, c9_8);
    // column 9
    wire s9_9, s9_10, s9_11, c10_9, c10_10, c10_11;
    full u_s9_9 (r4[1], r3[3], c9_6, s9_9, c10_9);
    full u_s9_10 (r2[5], r1[7], r0[9], s9_10, c10_10);
    full u_s9_11 (s9_9, c9_7, s9_10, s9_11, c10_11);
    // column 10
    wire s10_12, s10_13, s10_14, s10_15, c11_12, c11_13, c11_14, c11_15;
    half u_s10_12 (r5[0], r4[2], s10_12, c11_12);
    full u_s10_13 (r3[4], r2[6], s10_12, s10_13, c11_13);
    full u_s10_14 (r1[8], c10_9, r0[10], s10_14, c11_14);
    full u_s10_15 (c10_10, s10_13, s10_14, s10_15, c11_15);
    // column 11
    wire s11_16, s11_17, s11_18, s11_19, c12_16, c12_17, c12_18, c12_19;
    full u_s11_16 (r5[1], r4[3], c11_12, s11_16, c12_16);
    full u_s11_17 (r3[5], r2[7], r1[9], s11_17, c12_17);
    full u_s11_18 (r0[11], s11_16, c11_13, s11_18, c12_18);
    full u_s11_19 (c11_14, s11_17, s11_18, s11_19, c12_19);
    // column 12
    wire s12_20, s12_21, s12_22, s12_23, s12_24, c13_20, c13_21, c13_22, c13_23, c13_24;
    half u_s12_20 (r6[0], r5[2], s12_20, c13_20);
    full u_s12_21 (r4[4], r3[6], s12_20, s12_21, c13_21);
    full u_s12_22 (r2[8], c12_16, r1[10], s12_22, c13_22);
    full u_s12_23 (r0[12], c12_17, s12_21, s12_23, c13_23);
    full u_s12_24 (c12_18, s12_22, s12_23, s12_24, c13_24);
    // column 13
    wire s13_25, s13_26, s13_27, s13_28, s13_29, c14_25, c14_26, c14_27, c14_28, c14_29;
    full u_s13_25 (r6[1], r5[3], c13_20, s13_25, c14_25);
    full u_s13_26 (r4[5], r3[7], r2[9], s13_26, c14_26);
    full u_s13_27 (r1[11], r0[13], s13_25, s13_27, c14_27);
    full u_s13_28 (c13_21, c13_22, s13_26, s13_28, c14_28);
    full u_s13_29 (s13_27, c13_23, s13_28, s13_29, c14_29);
    // column 14
    wire s14_30, s14_31, s14_32, s14_33, s14_34, s14_35, c15_30, c15_31, c15_32, c15_33, c15_34, c15_35;
    half u_s14_30 (r7[0], r6[2], s14_30, c15_30);
    full u_s14_31 (r5[4], r4[6], s14_30, s14_31, c15_31);
    full u_s14_32 (r3[8], c14_25, r2[10], s14_32, c15_32);
    full u_s14_33 (r1[12], r0[14], c14_26, s14_33, c15_33);
    full u_s14_34 (s14_31, c14_27, s14_32, s14_34, c15_34);
    full u_s14_35 (s14_33, c14_28, s14_34, s14_35, c15_35);
    // column 15
    wire s15_36, s15_37, s15_38, s15_39, s15_40, s15_41, c16_36, c16_37, c16_38, c16_39, c16_40, c16_41;
    full u_s15_36 (r7[1], r6[3], c15_30, s15_36, c16_36);
    full u_s15_37 (r5[5], r4[7], r3[9], s15_37, c16_37);
    full u_s15_38 (r2[11], r1[13], r0[15], s15_38, c16_38);
    full u_s15_39 (s15_36, c15_31, c15_32, s15_39, c16_39);
    full u_s15_40 (s15_37, c15_33, s15_38, s15_40, c16_40);
    full u_s15_41 (s15_39, c15_34, s15_40, s15_41, c16_41);
    // column 16
    wire s16_42, s16_43, s16_44, s16_45, s16_46, s16_47, c17_42, c17_43, c17_44, c17_45, c17_46, c17_47;
    full u_s16_42 (r7[2], r6[4], r5[6], s16_42, c17_42);
    full u_s16_43 (r4[8], c16_36, r3[10], s16_43, c17_43);
    full u_s16_44 (r2[12], r1[14], r0[16], s16_44, c17_44);
    full u_s16_45 (c16_37, s16_42, c16_38, s16_45, c17_45);
    full u_s16_46 (s16_43, c16_39, s16_44, s16_46, c17_46);
    full u_s16_47 (s16_45, c16_40, s16_46, s16_47, c17_47);
    // column 17
    wire s17_48, s17_49, s17_50, s17_51, s17_52, s17_53, c18_48, c18_49, c18_50, c18_51, c18_52, c18_53;
    full u_s17_48 (r7[3], r6[5], r0[17], s17_48, c18_48);
    full u_s17_49 (r5[7], r4[9], r3[11], s17_49, c18_49);
    full u_s17_50 (r2[13], r1[15], c17_42, s17_50, c18_50);
    full u_s17_51 (s17_48, c17_43, s17_49, s17_51, c18_51);
    full u_s17_52 (c17_44, s17_50, c17_45, s17_52, c18_52);
    full u_s17_53 (s17_51, c17_46, s17_52, s17_53, c18_53);
    // column 18
    wire s18_54, s18_55, s18_56, s18_57, s18_58, s18_59, c19_54, c19_55, c19_56, c19_57, c19_58, c19_59;
    half u_s18_54 (r7[4], r6[6], s18_54, c19_54);
    full u_s18_55 (r5[8], r4[10], c18_48, s18_55, c19_55);
    full u_s18_56 (s18_54, r3[12], r2[14], s18_56, c19_56);
    full u_s18_57 (r1[16], c18_49, c18_50, s18_57, c19_57);
    full u_s18_58 (s18_55, s18_56, c18_51, s18_58, c19_58);
    full u_s18_59 (s18_57, c18_52, s18_58, s18_59, c19_59);
    // column 19
    wire s19_60, s19_61, s19_62, s19_63, s19_64, s19_65, c20_60, c20_61, c20_62, c20_63, c20_64, c20_65;
    half u_s19_60 (r7[5], r1[17], s19_60, c20_60);
    full u_s19_61 (r6[7], r5[9], c19_54, s19_61, c20_61);
    full u_s19_62 (r4[11], r3[13], r2[15], s19_62, c20_62);
    full u_s19_63 (s19_60, c19_55, s19_61, s19_63, c20_63);
    full u_s19_64 (c19_56, s19_62, c19_57, s19_64, c20_64);
    full u_s19_65 (s19_63, c19_58, s19_64, s19_65, c20_65);
    // column 20
    wire s20_66, s20_67, s20_68, s20_69, s20_70, c21_66, c21_67, c21_68, c21_69, c21_70;
    full u_s20_66 (r7[6], c20_60, r6[8], s20_66, c21_66);
    full u_s20_67 (r5[10], r4[12], r3[14], s20_67, c21_67);
    full u_s20_68 (r2[16], c20_61, c20_62, s20_68, c21_68);
    full u_s20_69 (s20_66, s20_67, c20_63, s20_69, c21_69);
    full u_s20_70 (s20_68, c20_64, s20_69, s20_70, c21_70);
    // column 21
    wire s21_71, s21_72, s21_73, s21_74, s21_75, c22_71, c22_72, c22_73, c22_74, c22_75;
    half u_s21_71 (r2[17], r7[7], s21_71, c22_71);
    full u_s21_72 (r6[9], r5[11], r4[13], s21_72, c22_72);
    full u_s21_73 (r3[15], s21_71, c21_66, s21_73, c22_73);
    full u_s21_74 (c21_67, s21_72, c21_68, s21_74, c22_74);
    full u_s21_75 (s21_73, c21_69, s21_74, s21_75, c22_75);
    // column 22
    wire s22_76, s22_77, s22_78, s22_79, c23_76, c23_77, c23_78, c23_79;
    full u_s22_76 (r7[8], c22_71, r6[10], s22_76, c23_76);
    full u_s22_77 (r5[12], r4[14], r3[16], s22_77, c23_77);
    full u_s22_78 (c22_72, s22_76, c22_73, s22_78, c23_78);
    full u_s22_79 (s22_77, c22_74, s22_78, s22_79, c23_79);
    // column 23
    wire s23_80, s23_81, s23_82, s23_83, c24_80, c24_81, c24_82, c24_83;
    half u_s23_80 (r3[17], r7[9], s23_80, c24_80);
    full u_s23_81 (r6[11], r5[13], r4[15], s23_81, c24_81);
    full u_s23_82 (s23_80, c23_76, c23_77, s23_82, c24_82);
    full u_s23_83 (s23_81, c23_78, s23_82, s23_83, c24_83);
    // column 24
    wire s24_84, s24_85, s24_86, c25_84, c25_85, c25_86;
    full u_s24_84 (r7[10], c24_80, r6[12], s24_84, c25_84);
    full u_s24_85 (r5[14], r4[16], c24_81, s24_85, c25_85);
    full u_s24_86 (s24_84, s24_85, c24_82, s24_86, c25_86);
    // column 25
    wire s25_87, s25_88, s25_89, c26_87, c26_88, c26_89;
    half u_s25_87 (r4[17], r7[11], s25_87, c26_87);
    full u_s25_88 (r6[13], r5[15], s25_87, s25_88, c26_88);
    full u_s25_89 (c25_84, s25_88, c25_85, s25_89, c26_89);
    // column 26
    wire s26_90, s26_91, c27_90, c27_91;
    full u_s26_90 (r7[12], c26_87, r6[14], s26_90, c27_90);
    full u_s26_91 (r5[16], c26_88, s26_90, s26_91, c27_91);
    // column 27
    wire s27_92, s27_93, c28_92, c28_93;
    half u_s27_92 (r5[17], r7[13], s27_92, c28_92);
    full u_s27_93 (r6[15], s27_92, c27_90, s27_93, c28_93);
    // column 28
    wire s28_94, c29_94;
    full u_s28_94 (r7[14], c28_92, r6[16], s28_94, c29_94);
    // column 29
    wire s29_95, c30_95;
    half u_s29_95 (r6[17], r7[15], s29_95, c30_95);

    // Per column: g generates, t passes a carry, h is the sum without carry.
    wire h0 = r0[0];
    wire h1 = r0[1]; wire t1_1 = r0[1];
    wire h2 = r1[0] ^ r0[2]; wire g2_2 = r1[0] & r0[2]; wire t2_2 = r1[0] | r0[2];
    wire h3 = r1[1] ^ r0[3]; wire g3_3 = r1[1] & r0[3]; wire t3_3 = r1[1] | r0[3];
    wire h4 = r0[4] ^ s4_0; wire g4_4 = r0[4] & s4_0; wire t4_4 = r0[4] | s4_0;
    wire h5 = r0[5] ^ s5_1; wire g5_5 = r0[5] & s5_1; wire t5_5 = r0[5] | s5_1;
    wire h6 = c6_1 ^ s6_3; wire g6_6 = c6_1 & s6_3; wire t6_6 = c6_1 | s6_3;
    wire h7 = c7_3 ^ s7_5; wire g7_7 = c7_3 & s7_5; wire t7_7 = c7_3 | s7_5;
    wire h8 = c8_5 ^ s8_8; wire g8_8 = c8_5 & s8_8; wire t8_8 = c8_5 | s8_8;
    wire h9 = c9_8 ^ s9_11; wire g9_9 = c9_8 & s9_11; wire t9_9 = c9_8 | s9_11;
    wire h10 = c10_11 ^ s10_15; wire g10_10 = c10_11 & s10_15; wire t10_10 = c10_11 | s10_15;
    wire h11 = c11_15 ^ s11_19; wire g11_11 = c11_15 & s11_19; wire t11_11 = c11_15 | s11_19;
    wire h12 = c12_19 ^ s12_24; wire g12_12 = c12_19 & s12_24; wire t12_12 = c12_19 | s12_24;
    wire h13 = c13_24 ^ s13_29; wire g13_13 = c13_24 & s13_29; wire t13_13 = c13_24 | s13_29;
    wire h14 = c14_29 ^ s14_35; wire g14_14 = c14_29 & s14_35; wire t14_14 = c14_29 | s14_35;
    wire h15 = c15_35 ^ s15_41; wire g15_15 = c15_35 & s15_41; wire t15_15 = c15_35 | s15_41;
    wire h16 = c16_41 ^ s16_47; wire g16_16 = c16_41 & s16_47; wire t16_16 = c16_41 | s16_47;
    wire h17 = c17_47 ^ s17_53; wire g17_17 = c17_47 & s17_53; wire t17_17 = c17_47 | s17_53;
    wire h18 = c18_53 ^ s18_59; wire g18_18 = c18_53 & s18_59; wire t18_18 = c18_53 | s18_59;
    wire h19 = c19_59 ^ s19_65; wire g19_19 = c19_59 & s19_65; wire t19_19 = c19_59 | s19_65;
    wire h20 = c20_65 ^ s20_70; wire g20_20 = c20_65 & s20_70; wire t20_20 = c20_65 | s20_70;
    wire h21 = c21_70 ^ s21_75; wire g21_21 = c21_70 & s21_75; wire t21_21 = c21_70 | s21_75;
    wire h22 = c22_75 ^ s22_79; wire g22_22 = c22_75 & s22_79; wire t22_22 = c22_75 | s22_79;
    wire h23 = c23_79 ^ s23_83; wire g23_23 = c23_79 & s23_83; wire t23_23 = c23_79 | s23_83;
    wire h24 = s24_86 ^ c24_83; wire g24_24 = s24_86 & c24_83; wire t24_24 = s24_86 | c24_83;
    wire h25 = c25_86 ^ s25_89; wire g25_25 = c25_86 & s25_89; wire t25_25 = c25_86 | s25_89;
    wire h26 = c26_89 ^ s26_91; wire g26_26 = c26_89 & s26_91; wire t26_26 = c26_89 | s26_91;
    wire h27 = s27_93 ^ c27_91; wire g27_27 = s27_93 & c27_91; wire t27_27 = s27_93 | c27_91;
    wire h28 = s28_94 ^ c28_93; wire g28_28 = s28_94 & c28_93; wire t28_28 = s28_94 | c28_93;
    wire h29 = s29_95 ^ c29_94; wire g29_29 = s29_95 & c29_94; wire t29_29 = s29_95 | c29_94;
    wire h30 = r7[16] ^ c30_95; wire g30_30 = r7[16] & c30_95; wire t30_30 = r7[16] | c30_95;
    wire h31 = r7[17];
    // Prefix spans: gI_J is the carry out of columns J to I.
    wire g11_10 = g11_11 | (t11_11 & g10_10);
    wire t11_10 = t11_11 & t10_10;
    wire g13_12 = g13_13 | (t13_13 & g12_12);
    wire t13_12 = t13_13 & t12_12;
    wire g15_14 = g15_15 | (t15_15 & g14_14);
    wire t15_14 = t15_15 & t14_14;
    wire g16_15 = g16_16 | (t16_16 & g15_15);
    wire t16_15 = t16_16 & t15_15;
    wire g19_18 = g19_19 | (t19_19 & g18_18);
    wire t19_18 = t19_19 & t18_18;
    wire g20_19 = g20_20 | (t20_20 & g19_19);
    wire t20_19 = t20_20 & t19_19;
    wire g21_20 = g21_21 | (t21_21 & g20_20);
    wire t21_20 = t21_21 & t20_20;
    wire g23_22 = g23_23 | (t23_23 & g22_22);
    wire t23_22 = t23_23 & t22_22;
    wire g26_25 = g26_26 | (t26_26 & g25_25);
    wire t26_25 = t26_26 & t25_25;
    wire g28_27 = g28_28 | (t28_28 & g27_27);
    wire t28_27 = t28_28 & t27_27;
    wire g2_0 = g2_2;
    wire g14_12 = g14_14 | (t14_14 & g13_12);
    wire t14_12 = t14_14 & t13_12;
    wire g17_15 = g17_17 | (t17_17 & g16_15);
    wire t17_15 = t17_17 & t16_15;
    wire g19_17 = g19_18 | (t19_18 & g17_17);
    wire t19_17 = t19_18 & t17_17;
    wire g20_18 = g20_19 | (t20_19 & g18_18);
    wire t20_18 = t20_19 & t18_18;
    wire g23_21 = g23_22 | (t23_22 & g21_21);
    wire t23_21 = t23_22 & t21_21;
    wire g24_22 = g24_24 | (t24_24 & g23_22);
    wire t24_22 = t24_24 & t23_22;
    wire g26_24 = g26_25 | (t26_25 & g24_24);
    wire t26_24 = t26_25 & t24_24;
    wire g3_0 = g3_3 | (t3_3 & g2_0);
    wire g21_18 = g21_20 | (t21_20 & g19_18);
    wire t21_18 = t21_20 & t19_18;
    wire g23_20 = g23_21 | (t23_21 & g20_20);
    wire t23_20 = t23_21 & t20_20;
    wire g27_24 = g27_27 | (t27_27 & g26_24);
    wire t27_24 = t27_27 & t26_24;
    wire g4_0 = g4_4 | (t4_4 & g3_0);
    wire g28_24 = g28_27 | (t28_27 & g26_24);
    wire t28_24 = t28_27 & t26_24;
    wire g5_0 = g5_5 | (t5_5 & g4_0);
    wire g29_24 = g29_29 | (t29_29 & g28_24);
    wire t29_24 = t29_29 & t28_24;
    wire g6_0 = g6_6 | (t6_6 & g5_0);
    wire g24_18 = g24_22 | (t24_22 & g21_18);
    wire t24_18 = t24_22 & t21_18;
    wire g26_20 = g26_24 | (t26_24 & g23_20);
    wire t26_20 = t26_24 & t23_20;
    wire g7_0 = g7_7 | (t7_7 & g6_0);
    wire g25_18 = g25_25 | (t25_25 & g24_18);
    wire t25_18 = t25_25 & t24_18;
    wire g27_20 = g27_24 | (t27_24 & g23_20);
    wire t27_20 = t27_24 & t23_20;
    wire g28_21 = g28_24 | (t28_24 & g23_21);
    wire t28_21 = t28_24 & t23_21;
    wire g8_0 = g8_8 | (t8_8 & g7_0);
    wire g29_21 = g29_24 | (t29_24 & g23_21);
    wire t29_21 = t29_24 & t23_21;
    wire g9_0 = g9_9 | (t9_9 & g8_0);
    wire g28_19 = g28_21 | (t28_21 & g20_19);
    wire t28_19 = t28_21 & t20_19;
    wire g29_20 = g29_21 | (t29_21 & g20_20);
    wire t29_20 = t29_21 & t20_20;
    wire g30_21 = g30_30 | (t30_30 & g29_21);
    wire t30_21 = t30_30 & t29_21;
    wire g10_0 = g10_10 | (t10_10 & g9_0);
    wire g11_0 = g11_10 | (t11_10 & g9_0);
    wire g12_0 = g12_12 | (t12_12 & g11_0);
    wire g13_0 = g13_12 | (t13_12 & g11_0);
    wire g14_0 = g14_12 | (t14_12 & g11_0);
    wire g15_0 = g15_14 | (t15_14 & g13_0);
    wire g16_0 = g16_15 | (t16_15 & g14_0);
    wire g17_0 = g17_15 | (t17_15 & g14_0);
    wire g18_0 = g18_18 | (t18_18 & g17_0);
    wire g19_0 = g19_17 | (t19_17 & g16_0);
    wire g20_0 = g20_18 | (t20_18 & g17_0);
    wire g21_0 = g21_18 | (t21_18 & g17_0);
    wire g22_0 = g22_22 | (t22_22 & g21_0);
    wire g23_0 = g23_20 | (t23_20 & g19_0);
    wire g24_0 = g24_18 | (t24_18 & g17_0);
    wire g25_0 = g25_18 | (t25_18 & g17_0);
    wire g26_0 = g26_20 | (t26_20 & g19_0);
    wire g27_0 = g27_20 | (t27_20 & g19_0);
    wire g28_0 = g28_19 | (t28_19 & g18_0);
    wire g29_0 = g29_20 | (t29_20 & g19_0);
    wire g30_0 = g30_21 | (t30_21 & g20_0);

    // The only register rank: all product bits and the valid bit.
    always @(posedge clk) begin
        out_valid <= ~rst & in_valid;
        p[0] <= h0;
        p[1] <= h1;
        p[2] <= h2;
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
