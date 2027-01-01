// Starting design: walk over the 32 input bits and count up at every one, then register the count.
// A run may edit or add files in design/ only.
// Keep the module name and ports: eval/tb.v depends on them.
module popcount32 (
    input  wire        clk,
    input  wire [31:0] a,
    output reg  [5:0]  count
);
    integer i;
    reg [5:0] sum;

    always @* begin
        sum = 6'd0;
        for (i = 0; i < 32; i = i + 1)
            if (a[i]) sum = sum + 6'd1;
    end

    always @(posedge clk) count <= sum;
endmodule
