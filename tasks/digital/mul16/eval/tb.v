// Frozen testbench: every accepted input must produce the right product, in order,
// after the same number of cycles. rst must keep out_valid low, and out_valid is never unknown.
`timescale 1ns / 1ps
module tb;
    reg clk = 0, rst = 1, in_valid = 0;
    reg [15:0] a = 0, b = 0;
    wire out_valid;
    wire [31:0] p;

    mul16 dut (.clk(clk), .rst(rst), .in_valid(in_valid), .a(a), .b(b),
               .out_valid(out_valid), .p(p));

    always #5 clk = ~clk;

    localparam N = 1024;
    reg [31:0] exp_q[0:N-1];
    integer cyc_q[0:N-1];
    integer wr = 0, rd = 0, cycle = 0, errors = 0, latency = -1;
    integer i, j, seed = 20261208, noise = 7;
    reg previous_rst = 0;
    reg [15:0] corner[0:7];

    // Samples the values the design saw and produced before this clock edge.
    always @(posedge clk) begin
        cycle <= cycle + 1;
        // Synchronous reset discards every in-flight product. An output that was
        // already valid at the reset edge is ignored. The next edge must be clean.
        previous_rst <= rst;
        if (rst) rd = wr;
        if (rst ? previous_rst && out_valid !== 1'b0 : (^out_valid) === 1'bx) begin
            errors = errors + 1;
            if (errors < 10) $display("ERROR: out_valid is %b with rst %b", out_valid, rst);
        end
        if (!rst && in_valid) begin
            exp_q[wr%N] = a * b;
            cyc_q[wr%N] = cycle;
            wr = wr + 1;
        end
        if (!rst && out_valid) begin
            if (rd == wr) begin
                errors = errors + 1;
                if (errors < 10) $display("ERROR: out_valid with no pending input");
            end else begin
                if (p !== exp_q[rd%N]) begin
                    errors = errors + 1;
                    if (errors < 10) $display("ERROR: got %h expected %h", p, exp_q[rd%N]);
                end
                if (latency == -1) latency = cycle - cyc_q[rd%N];
                else if (latency != cycle - cyc_q[rd%N]) begin
                    errors = errors + 1;
                    if (errors < 10) $display("ERROR: latency changed");
                end
                rd = rd + 1;
            end
        end
    end

    task send(input [15:0] x, input [15:0] y);
        begin
            @(negedge clk);
            in_valid = 1;
            a = x;
            b = y;
        end
    endtask

    initial begin
        corner[0] = 16'h0000; corner[1] = 16'h0001; corner[2] = 16'hffff; corner[3] = 16'h8000;
        corner[4] = 16'h7fff; corner[5] = 16'h5555; corner[6] = 16'haaaa; corner[7] = 16'h00ff;
        // Inputs offered during reset are not accepted.
        for (i = 0; i < 12; i = i + 1) begin
            @(negedge clk);
            in_valid = 1;
            a = $random(noise);
            b = $random(noise);
        end
        // Release reset directly after a valid offer. An idle interval before
        // release would hide stale inputs behind a reset on the final stage.
        @(negedge clk);
        in_valid = 0;
        rst = 0;
        repeat (9) @(negedge clk);
        for (i = 0; i < 8; i = i + 1)
            for (j = 0; j < 8; j = j + 1) send(corner[i], corner[j]);
        // Interrupt a full pipeline for exactly one rising edge. A design that
        // only clears the first stage can pass a long reset yet leak old work.
        @(negedge clk);
        rst = 1;
        in_valid = 1;
        a = 16'hffff;
        b = 16'h1234;
        @(negedge clk);
        rst = 0;
        in_valid = 0;
        repeat (9) @(negedge clk);
        // Repeat the full set so reset does not remove any corner test.
        for (i = 0; i < 8; i = i + 1)
            for (j = 0; j < 8; j = j + 1) send(corner[i], corner[j]);
        for (i = 0; i < 20000; i = i + 1) begin
            if ($random(seed) % 4 == 0) begin
                // Idle cycle with garbage on the data inputs.
                @(negedge clk);
                in_valid = 0;
                a = $random(seed);
                b = $random(seed);
            end else send($random(seed), $random(seed));
        end
        @(negedge clk);
        in_valid = 0;
        repeat (64) @(negedge clk);
        if (rd != wr) begin
            errors = errors + 1;
            $display("ERROR: %0d results never arrived", wr - rd);
        end
        $display("METRIC latency_cycles %0d", latency);
        if (errors == 0 && wr > 0) $display("TB PASS");
        else $display("TB FAIL (%0d errors)", errors);
        $finish;
    end
endmodule
