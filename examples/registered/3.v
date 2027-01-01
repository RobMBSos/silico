// SPDX-License-Identifier: Apache-2.0
//
// 16 x 16 unsigned multiplier, latency 1, all outputs directly from registers.
// Radix-4 digits 0 to 3 with 3a left in a partly redundant form: its carry
// chain is cut in the middle and the cut carry enters the compression tree.
// This shortens the 3a path and costs one more bit in each of the eight rows.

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

// 3 * a = t + 256 * k. The addition a + 2a is cut between columns 7 and 8.
// The carry k over the cut is not added: it becomes one more bit of each row.
module split_triple (input wire [15:0] a, output wire [17:0] t, output wire k);
    // Columns 1 to 7 add a[7:1] and a[6:0]. Columns 8 to 16 add a[15:8] and a[15:7].
    wire g1 = a[1] & (a[2] | a[0]);      // carry out of columns 1 and 2
    wire g2 = a[3] & (a[4] | a[2]), q2 = a[3] | (a[4] & a[2]);
    wire g3 = a[5] & (a[6] | a[4]), q3 = a[5] | (a[6] & a[4]);
    wire l3 = g1;
    wire l5 = g2 | (q2 & g1);
    wire l7 = g3 | (q3 & l5);
    wire l2 = a[1] & a[0];
    wire l4 = (a[3] & a[2]) | ((a[3] | a[2]) & l3);
    wire l6 = (a[5] & a[4]) | ((a[5] | a[4]) & l5);
    assign k = (a[7] & a[6]) | ((a[7] | a[6]) & l7);
    assign t[7:0] = {a[7:1] ^ a[6:0] ^ {l7, l6, l5, l4, l3, l2, 1'b0}, a[0]};

    wire u9  = a[8] & a[7];
    wire g5 = a[10] & (a[11] | a[9]),  q5 = a[10] | (a[11] & a[9]);
    wire g6 = a[12] & (a[13] | a[11]), q6 = a[12] | (a[13] & a[11]);
    wire g7 = a[14] & (a[15] | a[13]), q7 = a[14] | (a[15] & a[13]);
    wire v10 = (a[9] & a[8]) | ((a[9] | a[8]) & u9);
    wire u12 = g5 | (q5 & v10);
    wire u11 = (a[10] & a[9]) | ((a[10] | a[9]) & v10);
    wire u13 = (a[12] & a[11]) | ((a[12] | a[11]) & u12);
    wire u14 = g6 | (q6 & u12);
    wire u15 = (a[14] & a[13]) | ((a[14] | a[13]) & u14);
    wire u16 = (g7 | (q7 & g6)) | (q7 & q6 & u12);
    assign t[17:8] = {a[15] & u16, a[15] ^ u16,
                      a[15:8] ^ a[14:7] ^ {u15, u14, u13, u12, u11, v10, u9, 1'b0}};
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
    wire k3;
    split_triple hard_multiple (.a(a), .t(a3), .k(k3));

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
    // The cut carry of the rows with digit 3, eight columns above bit 0 of the row.
    wire e0 = b[1] & b[0] & k3;
    wire e1 = b[3] & b[2] & k3;
    wire e2 = b[5] & b[4] & k3;
    wire e3 = b[7] & b[6] & k3;
    wire e4 = b[9] & b[8] & k3;
    wire e5 = b[11] & b[10] & k3;
    wire e6 = b[13] & b[12] & k3;
    wire e7 = b[15] & b[14] & k3;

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
    full u_s8_6 (r4[0], r0[8], e0, s8_6, c9_6);
    full u_s8_7 (r3[2], r2[4], r1[6], s8_7, c9_7);
    full u_s8_8 (c8_4, s8_6, s8_7, s8_8, c9_8);
    // column 9
    wire s9_9, s9_10, s9_11, c10_9, c10_10, c10_11;
    full u_s9_9 (r4[1], r0[9], r3[3], s9_9, c10_9);
    full u_s9_10 (r2[5], r1[7], c9_6, s9_10, c10_10);
    full u_s9_11 (c9_7, s9_9, s9_10, s9_11, c10_11);
    // column 10
    wire s10_12, s10_13, s10_14, s10_15, c11_12, c11_13, c11_14, c11_15;
    full u_s10_12 (r5[0], r1[8], e1, s10_12, c11_12);
    full u_s10_13 (r4[2], r0[10], r3[4], s10_13, c11_13);
    full u_s10_14 (r2[6], c10_9, s10_12, s10_14, c11_14);
    full u_s10_15 (s10_13, c10_10, s10_14, s10_15, c11_15);
    // column 11
    wire s11_16, s11_17, s11_18, s11_19, c12_16, c12_17, c12_18, c12_19;
    full u_s11_16 (r5[1], r1[9], r4[3], s11_16, c12_16);
    full u_s11_17 (r0[11], r3[5], r2[7], s11_17, c12_17);
    full u_s11_18 (c11_12, c11_13, s11_16, s11_18, c12_18);
    full u_s11_19 (s11_17, c11_14, s11_18, s11_19, c12_19);
    // column 12
    wire s12_20, s12_21, s12_22, s12_23, s12_24, c13_20, c13_21, c13_22, c13_23, c13_24;
    full u_s12_20 (r6[0], r2[8], e2, s12_20, c13_20);
    full u_s12_21 (r5[2], r1[10], r4[4], s12_21, c13_21);
    full u_s12_22 (r0[12], r3[6], c12_16, s12_22, c13_22);
    full u_s12_23 (s12_20, c12_17, s12_21, s12_23, c13_23);
    full u_s12_24 (s12_22, c12_18, s12_23, s12_24, c13_24);
    // column 13
    wire s13_25, s13_26, s13_27, s13_28, s13_29, c14_25, c14_26, c14_27, c14_28, c14_29;
    full u_s13_25 (r6[1], r2[9], r5[3], s13_25, c14_25);
    full u_s13_26 (r1[11], r4[5], r0[13], s13_26, c14_26);
    full u_s13_27 (r3[7], c13_20, c13_21, s13_27, c14_27);
    full u_s13_28 (s13_25, c13_22, s13_26, s13_28, c14_28);
    full u_s13_29 (s13_27, c13_23, s13_28, s13_29, c14_29);
    // column 14
    wire s14_30, s14_31, s14_32, s14_33, s14_34, s14_35, c15_30, c15_31, c15_32, c15_33, c15_34, c15_35;
    full u_s14_30 (r7[0], r3[8], e3, s14_30, c15_30);
    full u_s14_31 (r6[2], r2[10], r5[4], s14_31, c15_31);
    full u_s14_32 (r1[12], r4[6], r0[14], s14_32, c15_32);
    full u_s14_33 (c14_25, s14_30, c14_26, s14_33, c15_33);
    full u_s14_34 (s14_31, c14_27, s14_32, s14_34, c15_34);
    full u_s14_35 (s14_33, c14_28, s14_34, s14_35, c15_35);
    // column 15
    wire s15_36, s15_37, s15_38, s15_39, s15_40, s15_41, c16_36, c16_37, c16_38, c16_39, c16_40, c16_41;
    full u_s15_36 (r7[1], r3[9], r6[3], s15_36, c16_36);
    full u_s15_37 (r2[11], r5[5], r1[13], s15_37, c16_37);
    full u_s15_38 (r4[7], c15_30, r0[15], s15_38, c16_38);
    full u_s15_39 (c15_31, s15_36, c15_32, s15_39, c16_39);
    full u_s15_40 (s15_37, c15_33, s15_38, s15_40, c16_40);
    full u_s15_41 (c15_34, s15_39, s15_40, s15_41, c16_41);
    // column 16
    wire s16_42, s16_43, s16_44, s16_45, s16_46, s16_47, s16_48, c17_42, c17_43, c17_44, c17_45, c17_46, c17_47, c17_48;
    half u_s16_42 (r4[8], e4, s16_42, c17_42);
    full u_s16_43 (r7[2], r3[10], r6[4], s16_43, c17_43);
    full u_s16_44 (r2[12], s16_42, r5[6], s16_44, c17_44);
    full u_s16_45 (r1[14], r0[16], c16_36, s16_45, c17_45);
    full u_s16_46 (c16_37, s16_43, c16_38, s16_46, c17_46);
    full u_s16_47 (s16_44, s16_45, c16_39, s16_47, c17_47);
    full u_s16_48 (s16_46, c16_40, s16_47, s16_48, c17_48);
    // column 17
    wire s17_49, s17_50, s17_51, s17_52, s17_53, s17_54, s17_55, c18_49, c18_50, c18_51, c18_52, c18_53, c18_54, c18_55;
    half u_s17_49 (r4[9], r7[3], s17_49, c18_49);
    full u_s17_50 (c17_42, r3[11], r6[5], s17_50, c18_50);
    full u_s17_51 (r0[17], r2[13], r5[7], s17_51, c18_51);
    full u_s17_52 (s17_49, r1[15], c17_43, s17_52, c18_52);
    full u_s17_53 (c17_44, c17_45, s17_50, s17_53, c18_53);
    full u_s17_54 (s17_51, s17_52, c17_46, s17_54, c18_54);
    full u_s17_55 (c17_47, s17_53, s17_54, s17_55, c18_55);
    // column 18
    wire s18_56, s18_57, s18_58, s18_59, s18_60, s18_61, s18_62, c19_56, c19_57, c19_58, c19_59, c19_60, c19_61, c19_62;
    half u_s18_56 (r5[8], e5, s18_56, c19_56);
    full u_s18_57 (r4[10], r7[4], r3[12], s18_57, c19_57);
    full u_s18_58 (c18_49, s18_56, r6[6], s18_58, c19_58);
    full u_s18_59 (r2[14], r1[16], c18_50, s18_59, c19_59);
    full u_s18_60 (c18_51, s18_57, s18_58, s18_60, c19_60);
    full u_s18_61 (c18_52, s18_59, c18_53, s18_61, c19_61);
    full u_s18_62 (s18_60, c18_54, s18_61, s18_62, c19_62);
    // column 19
    wire s19_63, s19_64, s19_65, s19_66, s19_67, s19_68, c20_63, c20_64, c20_65, c20_66, c20_67, c20_68;
    full u_s19_63 (r5[9], c19_56, r4[11], s19_63, c20_63);
    full u_s19_64 (r7[5], r1[17], r3[13], s19_64, c20_64);
    full u_s19_65 (r6[7], r2[15], c19_57, s19_65, c20_65);
    full u_s19_66 (c19_58, s19_63, s19_64, s19_66, c20_66);
    full u_s19_67 (c19_59, s19_65, c19_60, s19_67, c20_67);
    full u_s19_68 (s19_66, c19_61, s19_67, s19_68, c20_68);
    // column 20
    wire s20_69, s20_70, s20_71, s20_72, s20_73, s20_74, c21_69, c21_70, c21_71, c21_72, c21_73, c21_74;
    half u_s20_69 (r6[8], e6, s20_69, c21_69);
    full u_s20_70 (r5[10], r4[12], s20_69, s20_70, c21_70);
    full u_s20_71 (r7[6], r3[14], r2[16], s20_71, c21_71);
    full u_s20_72 (c20_63, c20_64, s20_70, s20_72, c21_72);
    full u_s20_73 (c20_65, s20_71, c20_66, s20_73, c21_73);
    full u_s20_74 (s20_72, c20_67, s20_73, s20_74, c21_74);
    // column 21
    wire s21_75, s21_76, s21_77, s21_78, s21_79, c22_75, c22_76, c22_77, c22_78, c22_79;
    full u_s21_75 (r6[9], c21_69, r5[11], s21_75, c22_75);
    full u_s21_76 (r2[17], r4[13], r7[7], s21_76, c22_76);
    full u_s21_77 (r3[15], c21_70, s21_75, s21_77, c22_77);
    full u_s21_78 (c21_71, s21_76, c21_72, s21_78, c22_78);
    full u_s21_79 (s21_77, c21_73, s21_78, s21_79, c22_79);
    // column 22
    wire s22_80, s22_81, s22_82, s22_83, s22_84, c23_80, c23_81, c23_82, c23_83, c23_84;
    half u_s22_80 (r7[8], e7, s22_80, c23_80);
    full u_s22_81 (r6[10], r5[12], s22_80, s22_81, c23_81);
    full u_s22_82 (r4[14], r3[16], c22_75, s22_82, c23_82);
    full u_s22_83 (c22_76, s22_81, s22_82, s22_83, c23_83);
    full u_s22_84 (c22_77, c22_78, s22_83, s22_84, c23_84);
    // column 23
    wire s23_85, s23_86, s23_87, s23_88, c24_85, c24_86, c24_87, c24_88;
    full u_s23_85 (r7[9], c23_80, r6[11], s23_85, c24_85);
    full u_s23_86 (r3[17], r5[13], r4[15], s23_86, c24_86);
    full u_s23_87 (c23_81, s23_85, c23_82, s23_87, c24_87);
    full u_s23_88 (s23_86, c23_83, s23_87, s23_88, c24_88);
    // column 24
    wire s24_89, s24_90, s24_91, c25_89, c25_90, c25_91;
    full u_s24_89 (r7[10], r6[12], r5[14], s24_89, c25_89);
    full u_s24_90 (r4[16], c24_85, c24_86, s24_90, c25_90);
    full u_s24_91 (s24_89, c24_87, s24_90, s24_91, c25_91);
    // column 25
    wire s25_92, s25_93, s25_94, c26_92, c26_93, c26_94;
    half u_s25_92 (r7[11], r4[17], s25_92, c26_92);
    full u_s25_93 (r6[13], r5[15], s25_92, s25_93, c26_93);
    full u_s25_94 (c25_89, c25_90, s25_93, s25_94, c26_94);
    // column 26
    wire s26_95, s26_96, c27_95, c27_96;
    full u_s26_95 (r7[12], r6[14], r5[16], s26_95, c27_95);
    full u_s26_96 (c26_92, c26_93, s26_95, s26_96, c27_96);
    // column 27
    wire s27_97, s27_98, c28_97, c28_98;
    half u_s27_97 (r5[17], r7[13], s27_97, c28_97);
    full u_s27_98 (r6[15], s27_97, c27_95, s27_98, c28_98);
    // column 28
    wire s28_99, c29_99;
    full u_s28_99 (r7[14], r6[16], c28_97, s28_99, c29_99);
    // column 29
    wire s29_100, c30_100;
    half u_s29_100 (r6[17], r7[15], s29_100, c30_100);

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
    wire h16 = c16_41 ^ s16_48; wire g16_16 = c16_41 & s16_48; wire t16_16 = c16_41 | s16_48;
    wire h17 = c17_48 ^ s17_55; wire g17_17 = c17_48 & s17_55; wire t17_17 = c17_48 | s17_55;
    wire h18 = c18_55 ^ s18_62; wire g18_18 = c18_55 & s18_62; wire t18_18 = c18_55 | s18_62;
    wire h19 = c19_62 ^ s19_68; wire g19_19 = c19_62 & s19_68; wire t19_19 = c19_62 | s19_68;
    wire h20 = c20_68 ^ s20_74; wire g20_20 = c20_68 & s20_74; wire t20_20 = c20_68 | s20_74;
    wire h21 = c21_74 ^ s21_79; wire g21_21 = c21_74 & s21_79; wire t21_21 = c21_74 | s21_79;
    wire h22 = c22_79 ^ s22_84; wire g22_22 = c22_79 & s22_84; wire t22_22 = c22_79 | s22_84;
    wire h23 = c23_84 ^ s23_88; wire g23_23 = c23_84 & s23_88; wire t23_23 = c23_84 | s23_88;
    wire h24 = c24_88 ^ s24_91; wire g24_24 = c24_88 & s24_91; wire t24_24 = c24_88 | s24_91;
    wire h25 = c25_91 ^ s25_94; wire g25_25 = c25_91 & s25_94; wire t25_25 = c25_91 | s25_94;
    wire h26 = c26_94 ^ s26_96; wire g26_26 = c26_94 & s26_96; wire t26_26 = c26_94 | s26_96;
    wire h27 = s27_98 ^ c27_96; wire g27_27 = s27_98 & c27_96; wire t27_27 = s27_98 | c27_96;
    wire h28 = s28_99 ^ c28_98; wire g28_28 = s28_99 & c28_98; wire t28_28 = s28_99 | c28_98;
    wire h29 = c29_99 ^ s29_100; wire g29_29 = c29_99 & s29_100; wire t29_29 = c29_99 | s29_100;
    wire h30 = r7[16] ^ c30_100; wire g30_30 = r7[16] & c30_100; wire t30_30 = r7[16] | c30_100;
    wire h31 = r7[17];
    // Prefix spans: gI_J is the carry out of columns J to I.
    wire g10_9 = g10_10 | (t10_10 & g9_9);
    wire t10_9 = t10_10 & t9_9;
    wire g12_11 = g12_12 | (t12_12 & g11_11);
    wire t12_11 = t12_12 & t11_11;
    wire g14_13 = g14_14 | (t14_14 & g13_13);
    wire t14_13 = t14_14 & t13_13;
    wire g16_15 = g16_16 | (t16_16 & g15_15);
    wire t16_15 = t16_16 & t15_15;
    wire g18_17 = g18_18 | (t18_18 & g17_17);
    wire t18_17 = t18_18 & t17_17;
    wire g20_19 = g20_20 | (t20_20 & g19_19);
    wire t20_19 = t20_20 & t19_19;
    wire g24_23 = g24_24 | (t24_24 & g23_23);
    wire t24_23 = t24_24 & t23_23;
    wire g26_25 = g26_26 | (t26_26 & g25_25);
    wire t26_25 = t26_26 & t25_25;
    wire g2_0 = g2_2;
    wire g21_19 = g21_21 | (t21_21 & g20_19);
    wire t21_19 = t21_21 & t20_19;
    wire g24_22 = g24_23 | (t24_23 & g22_22);
    wire t24_22 = t24_23 & t22_22;
    wire g27_25 = g27_27 | (t27_27 & g26_25);
    wire t27_25 = t27_27 & t26_25;
    wire g3_0 = g3_3 | (t3_3 & g2_0);
    wire g18_15 = g18_17 | (t18_17 & g16_15);
    wire t18_15 = t18_17 & t16_15;
    wire g22_19 = g22_22 | (t22_22 & g21_19);
    wire t22_19 = t22_22 & t21_19;
    wire g24_21 = g24_22 | (t24_22 & g21_21);
    wire t24_21 = t24_22 & t21_21;
    wire g28_25 = g28_28 | (t28_28 & g27_25);
    wire t28_25 = t28_28 & t27_25;
    wire g4_0 = g4_4 | (t4_4 & g3_0);
    wire g23_19 = g23_23 | (t23_23 & g22_19);
    wire t23_19 = t23_23 & t22_19;
    wire g29_25 = g29_29 | (t29_29 & g28_25);
    wire t29_25 = t29_29 & t28_25;
    wire g5_0 = g5_5 | (t5_5 & g4_0);
    wire g20_15 = g20_19 | (t20_19 & g18_15);
    wire t20_15 = t20_19 & t18_15;
    wire g24_19 = g24_21 | (t24_21 & g20_19);
    wire t24_19 = t24_21 & t20_19;
    wire g6_0 = g6_6 | (t6_6 & g5_0);
    wire g25_19 = g25_25 | (t25_25 & g24_19);
    wire t25_19 = t25_25 & t24_19;
    wire g7_0 = g7_7 | (t7_7 & g6_0);
    wire g26_19 = g26_25 | (t26_25 & g24_19);
    wire t26_19 = t26_25 & t24_19;
    wire g28_21 = g28_25 | (t28_25 & g24_21);
    wire t28_21 = t28_25 & t24_21;
    wire g8_0 = g8_8 | (t8_8 & g7_0);
    wire g27_19 = g27_25 | (t27_25 & g24_19);
    wire t27_19 = t27_25 & t24_19;
    wire g29_21 = g29_25 | (t29_25 & g24_21);
    wire t29_21 = t29_25 & t24_21;
    wire g9_0 = g9_9 | (t9_9 & g8_0);
    wire g30_21 = g30_30 | (t30_30 & g29_21);
    wire t30_21 = t30_30 & t29_21;
    wire g10_0 = g10_9 | (t10_9 & g8_0);
    wire g11_0 = g11_11 | (t11_11 & g10_0);
    wire g12_0 = g12_11 | (t12_11 & g10_0);
    wire g13_0 = g13_13 | (t13_13 & g12_0);
    wire g14_0 = g14_13 | (t14_13 & g12_0);
    wire g15_0 = g15_15 | (t15_15 & g14_0);
    wire g16_0 = g16_15 | (t16_15 & g14_0);
    wire g17_0 = g17_17 | (t17_17 & g16_0);
    wire g18_0 = g18_15 | (t18_15 & g14_0);
    wire g19_0 = g19_19 | (t19_19 & g18_0);
    wire g20_0 = g20_15 | (t20_15 & g14_0);
    wire g21_0 = g21_19 | (t21_19 & g18_0);
    wire g22_0 = g22_19 | (t22_19 & g18_0);
    wire g23_0 = g23_19 | (t23_19 & g18_0);
    wire g24_0 = g24_19 | (t24_19 & g18_0);
    wire g25_0 = g25_19 | (t25_19 & g18_0);
    wire g26_0 = g26_19 | (t26_19 & g18_0);
    wire g27_0 = g27_19 | (t27_19 & g18_0);
    wire g28_0 = g28_21 | (t28_21 & g20_0);
    wire g29_0 = g29_21 | (t29_21 & g20_0);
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
