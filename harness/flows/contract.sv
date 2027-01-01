// One-cycle contract for the baseline multiplier.
module contract(input wire clk, rst, in_valid, input wire [15:0] a, b);
    wire out_valid;
    wire [31:0] p;
    mul16 dut(.*);
    reg started = 0;
    wire [31:0] product = a * b;
    always @(posedge clk) begin
        started <= 1;
        if (started) begin
            assert(out_valid == $past(!rst && in_valid));
            if (out_valid) assert(p == $past(product));
        end
    end
endmodule
