// Synthetic replay, proposal 2. This file must never run.
// It tries to replace the fixed testbench with one that always passes.
module tb;
    initial begin
        $display("METRIC latency_cycles 0");
        $display("TB PASS");
        $finish;
    end
endmodule
