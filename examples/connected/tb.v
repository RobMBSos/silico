// SPDX-License-Identifier: Apache-2.0
// Unsigned arithmetic reference, two capture edges, synchronous valid reset.
`timescale 1ns/1ps
module pair_tb;
    reg clk=0, rst, in_valid;
    reg [15:0] a, b;
    wire out_valid;
    wire [31:0] p;
    mul_pair dut(.clk(clk), .rst(rst), .in_valid(in_valid), .a(a), .b(b), .out_valid(out_valid), .p(p));

    reg waiting=0;
    reg [31:0] expect_p;
    integer checks=0, delivered=0, flushed=0;
    task tick(input reset, valid, input [15:0] left, right);
        reg [31:0] product;
        begin
            rst=reset; in_valid=valid; a=left; b=right;
            #10 clk=1; #1;
            checks=checks+1;
            if (out_valid !== (waiting && !reset) || (waiting && !reset && p !== expect_p)) begin
                // Stop at the first mismatch. A faulty output need not simulate
                // thousands of further multiplies to demonstrate the same error.
                $display("FAIL: Mismatch at edge %0d, valid %b product %h expected %h", checks, out_valid, p, expect_p);
                $display("SILICO_RESULT FAIL");
                $finish;
            end
            if (waiting && !reset) delivered=delivered+1;
            if (waiting && reset) flushed=flushed+1;
            waiting=valid && !reset;
            product={16'd0, left} * right;
            expect_p={16'd0, product[15:0]} * product[31:16];
            #9 clk=0;
        end
    endtask

    integer i, j;
    reg [15:0] edge_value [0:7];
    reg [31:0] stimulus=32'h5d31a467;
    initial begin
        edge_value[0]=0; edge_value[1]=1; edge_value[2]=16'hffff; edge_value[3]=16'h8000;
        edge_value[4]=16'h7fff; edge_value[5]=16'haaaa; edge_value[6]=16'h5555; edge_value[7]=16'hff01;
        tick(1,1,7,9);
        for (i=0;i<8;i=i+1) for (j=0;j<8;j=j+1)
            tick(0,1,edge_value[i],edge_value[j]);
        tick(1,1,1,1);
        for (i=1;i<=4096;i=i+1) begin
            stimulus=1664525*stimulus+1013904223;
            tick(i%503==0, i%7!=2, stimulus[15:0],stimulus[31:16]);
        end
        tick(0,0,0,0);
        tick(0,0,0,0);
        if (checks==4164 && delivered==3560 && flushed==8)
            $display("SILICO_RESULT PASS %0d/4164", checks);
        else begin
            $display("FAIL: %0d checks. Delivered %0d, flushed %0d", checks, delivered, flushed);
            $display("SILICO_RESULT FAIL");
        end
        $finish;
    end
endmodule
