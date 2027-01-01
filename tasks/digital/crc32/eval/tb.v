// Fixed testbench. It prints TB PASS once, or TB FAIL.
// The evaluator runs it twice: on the RTL and on the synthesized netlist.
`timescale 1ns / 1ps
module tb;
    reg clk = 0;
    reg rst, en;
    reg [7:0] data;
    wire [31:0] crc;
    reg [31:0] model;
    reg [71:0] text;
    integer i, errors = 0, checks = 0, seed = 20261214;

    crc32 dut (.clk(clk), .rst(rst), .en(en), .data(data), .crc(crc));

    always #5 clk = ~clk;

    // Reference: CRC-32 of IEEE 802.3, reflected polynomial 0xEDB88320, one byte.
    function [31:0] next_crc(input [31:0] c, input [7:0] d);
        integer k;
        begin
            next_crc = c ^ {24'd0, d};
            for (k = 0; k < 8; k = k + 1)
                next_crc = next_crc[0] ? (next_crc >> 1) ^ 32'hEDB88320 : next_crc >> 1;
        end
    endfunction

    // The inputs change after a falling edge, the design samples them on the rising
    // edge and the output is read on the next falling edge.
    task step(input r, input e, input [7:0] d);
        begin
            #1;
            rst = r;
            en = e;
            data = d;
            @(negedge clk);
            if (r) model = 32'hFFFFFFFF;
            else if (e) model = next_crc(model, d);
            checks = checks + 1;
            if (crc !== ~model) begin
                errors = errors + 1;
                if (errors < 10) $display("ERROR: check %0d gave %h, expected %h", checks, crc, ~model);
            end
        end
    endtask

    initial begin
        @(negedge clk);
        // Known answer: the nine characters "123456789" give 0xCBF43926.
        step(1'b1, 1'b0, 8'h00);
        text = "123456789";
        for (i = 8; i >= 0; i = i - 1) step(1'b0, 1'b1, text[8*i +: 8]);
        if (crc !== 32'hCBF43926) begin
            errors = errors + 1;
            $display("ERROR: check value is %h, expected cbf43926", crc);
        end
        // A synchronous reset must ignore a pulse strictly between two rising
        // edges. Check a known nonzero state with no new byte enabled.
        #1;
        en = 0;
        rst = 1;
        #2;
        rst = 0;
        @(negedge clk);
        checks = checks + 1;
        if (crc !== ~model) begin
            errors = errors + 1;
            $display("ERROR: reset between rising edges changed %h to %h", ~model, crc);
        end
        // An empty message, then a byte that must be ignored while en is low.
        step(1'b1, 1'b1, 8'hff);
        step(1'b0, 1'b0, 8'ha5);
        step(1'b0, 1'b1, 8'h00);
        step(1'b0, 1'b1, 8'hff);
        // Random stream: a byte on three cycles out of four, a reset now and then.
        for (i = 0; i < 6000; i = i + 1)
            step($random(seed) % 64 == 0, $random(seed) % 4 != 0, $random(seed));
        if (errors == 0 && checks == 6015) $display("TB PASS");
        else $display("TB FAIL (%0d errors in %0d checks)", errors, checks);
        $finish;
    end
endmodule
