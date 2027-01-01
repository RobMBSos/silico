// After each register is split into Q and D, take one rising-edge step.
// The next input and the incoming state are both free. Expect zero mismatch.
module obligation #(
    parameter STATE_BITS = 6
) (
    input wire [31:0] a, next_word,
    input wire [STATE_BITS-1:0] state,
    output wire diff
);
    wire [STATE_BITS-1:0] after;
    wire [5:0] count;
    popcount32 sample(.a(a), .prior(state), .following(after));
    popcount32 read_output(.a(next_word), .prior(after), .count(count));
    wire [5:0] expected = $countones(a);
    assign diff = count != expected;
endmodule
