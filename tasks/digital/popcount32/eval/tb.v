// Fixed testbench. It prints TB PASS once, or TB FAIL.
// The evaluator runs it twice: on the RTL and on the synthesized netlist.
`timescale 1ns / 1ps
module tb;
    reg clk = 0;
    reg [31:0] a;
    wire [5:0] count;
    integer i, errors = 0, checks = 0, seed = 20261214;

    popcount32 dut (.clk(clk), .a(a), .count(count));

    always #5 clk = ~clk;

    function [5:0] ones(input [31:0] x);
        integer k;
        begin
            ones = 6'd0;
            for (k = 0; k < 32; k = k + 1) ones = ones + x[k];
        end
    endfunction

    // Change the word after sampling it. A combinational count or even one
    // unregistered bit must not follow the new input before the next clock.
    task check(input [31:0] x);
        begin
            #1;
            a = x;
            @(posedge clk);
            #1;
            a = ~x;
            @(negedge clk);
            checks = checks + 1;
            if (count !== ones(x)) begin
                errors = errors + 1;
                if (errors < 10) $display("ERROR: %h gave %0d, expected %0d", x, count, ones(x));
            end
        end
    endtask

    initial begin
        @(negedge clk);
        check(32'h00000000);
        check(32'hffffffff);
        check(32'h55555555);
        check(32'haaaaaaaa);
        check(32'h0000ffff);
        check(32'hffff0000);
        check(32'h80000001);
        for (i = 0; i < 32; i = i + 1) check(32'h1 << i);
        for (i = 0; i < 32; i = i + 1) check(~(32'h1 << i));
        for (i = 0; i <= 32; i = i + 1) check(~(32'hffffffff << i));
        for (i = 0; i < 3000; i = i + 1) check($random(seed));
        // Sparse and dense words.
        for (i = 0; i < 500; i = i + 1) check($random(seed) & $random(seed) & $random(seed));
        for (i = 0; i < 500; i = i + 1) check($random(seed) | $random(seed) | $random(seed));
        if (errors == 0 && checks == 4104) $display("TB PASS");
        else $display("TB FAIL (%0d errors in %0d checks)", errors, checks);
        $finish;
    end
endmodule
