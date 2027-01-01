// SPDX-License-Identifier: Apache-2.0
// A port recorder for scripts/check_frame.py. There is no scoreboard here.
// One stimulus word is {rst_n, in_valid, out_ready, in_last, in_data}.
// One trace word is {0, dropped, in_ready, out_valid, last, data}.
// Mask unused output bits so simulators need not agree on empty memory.
`timescale 1ns/1ps
module frame_trace;
  reg clk, rst_n, in_valid, in_last, out_ready;
  reg [7:0] in_data;
  wire in_ready, out_valid, out_last;
  wire [7:0] out_data, dropped;
  frame_guard dut (.clk(clk), .rst_n(rst_n), .in_valid(in_valid), .in_last(in_last),
                   .in_data(in_data), .in_ready(in_ready), .out_valid(out_valid),
                   .out_last(out_last), .out_data(out_data), .out_ready(out_ready),
                   .dropped(dropped));
  integer stimulus, trace, attempts;
  reg [11:0] word;
  reg accepted;
  initial begin
    clk = 0; rst_n = 1; in_valid = 0; in_last = 0; in_data = 0; out_ready = 0;
    stimulus = $fopen("stimulus.hex", "r");
    trace = $fopen("trace.hex", "w");
    if (stimulus == 0 || trace == 0) $fatal(1, "Cannot open trace files");
    #1;
    while ($fscanf(stimulus, "%h", word) == 1) begin
      {rst_n, in_valid, out_ready, in_last, in_data} = word;
      attempts = 0;
      accepted = 0;
      while (!accepted) begin
        // Keep a stalled byte stable. A blocked receiver waits four cycles.
        if (attempts >= 4) out_ready = 1;
        if (attempts == 32) $fatal(1, "Input stalled");
        #4;
        $fdisplay(trace, "%05h", {1'b0, dropped, in_ready, out_valid,
                                  out_valid ? {out_last, out_data} : 9'b0});
        accepted = !in_valid || in_ready;
        #1 clk = 1;
        #5 clk = 0;
        attempts = attempts + 1;
      end
    end
    $fclose(stimulus);
    $fclose(trace);
    $finish;
  end
endmodule
