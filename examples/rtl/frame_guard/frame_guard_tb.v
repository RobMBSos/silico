// SPDX-License-Identifier: Apache-2.0
// Testbench of frame_guard. It uses only the ports, so it also runs on the gates.
//
// The expected result does not come from the circuit. The CRC is the remainder of a long division
// of the whole message, checked first against a published value, and a plain list holds the bytes
// that have to come out. All stimulus is fixed: two runs print the same.
`timescale 1ns/1ps
module frame_guard_tb;
  reg        clk, rst_n, in_valid, in_last, out_ready;
  reg  [7:0] in_data;
  wire       in_ready, out_valid, out_last;
  wire [7:0] out_data, dropped;

  frame_guard dut (
    .clk(clk), .rst_n(rst_n), .in_valid(in_valid), .in_last(in_last), .in_data(in_data), .in_ready(in_ready),
    .out_valid(out_valid), .out_last(out_last), .out_data(out_data), .out_ready(out_ready), .dropped(dropped)
  );
  always #10 clk = !clk;

  // seen and wanted count bytes, and lost is what dropped should show: a reset clears it.
  // The totals of the last line run through every reset: frames that left whole, that were
  // refused, and that were released but erased by a reset before their last byte left.
  integer    wrong, i, k, n, seen, wanted, lost, kind;
  integer    frames, arrived, refused, erased;
  reg  [8:0] list [0:8191];
  reg  [7:0] msg  [0:63];
  reg [31:0] lfsr, coin;
  reg  [1:0] pace;
  reg        stalled;
  reg  [8:0] waited;

  task fail(input [8*28-1:0] what, input integer got, input integer want);
    begin
      wrong = wrong + 1;
      if (wrong <= 10) $display("FAIL at %0t: %0s, got %0h, expected %0h", $time, what, got, want);
    end
  endtask

  // A fixed sequence of numbers that look random.
  function [31:0] shuffled(input [31:0] x);
    reg [31:0] y;
    begin y = x ^ (x << 13); y = y ^ (y >> 17); shuffled = y ^ (y << 5); end
  endfunction

  // The remainder of msg[0..count-1], followed by eight zeros, divided by 1_0000_0111.
  function [7:0] remainder(input integer count);
    reg [519:0] rest;
    integer b;
    begin
      rest = 0;
      for (b = 0; b < count; b = b + 1) rest = (rest << 8) | msg[b];
      rest = rest << 8;
      for (b = 519; b >= 8; b = b - 1) if (rest[b]) rest = rest ^ (520'h107 << (b - 8));
      remainder = rest[7:0];
    end
  endfunction

  // Inputs change near the falling edge, far from the edge that the circuit uses.
  // The receiver: always ready, never ready, or ready now and then.
  always @(negedge clk) begin
    #1 coin = shuffled(coin);
    out_ready = pace == 0 ? 1'b1 : pace == 1 ? 1'b0 : coin[3:0] < 6;
  end

  // One nanosecond before each rising edge: what leaves has to be the next byte of the list, and it has to wait unchanged.
  always @(negedge clk) #9 if (rst_n) begin
    if (out_valid !== 1'b0 && out_valid !== 1'b1) fail("out_valid is unknown", out_valid, 0);
    if (in_ready !== 1'b0 && in_ready !== 1'b1) fail("in_ready is unknown", in_ready, 0);
    if (stalled && (out_valid !== 1'b1 || {out_last, out_data} !== waited)) fail("a waiting byte changed", {out_last, out_data}, waited);
    if (out_valid === 1'b1 && out_ready) begin
      if (seen >= wanted) fail("a byte that nobody sent", {out_last, out_data}, 0);
      else if ({out_last, out_data} !== list[seen]) fail("wrong byte", {out_last, out_data}, list[seen]);
      else if (out_last) arrived = arrived + 1;
      seen = seen + 1;
    end
    stalled = out_valid === 1'b1 && !out_ready;
    waited = {out_last, out_data};
  end else stalled = 0;

  // Between bytes in_valid is low and the other inputs carry rubbish, which has to be ignored.
  task put(input [7:0] data, input last);
    integer tries;
    begin
      in_valid = 1; in_data = data; in_last = last; tries = 0;
      #9;
      while (in_ready !== 1'b1 && tries < 400) begin tries = tries + 1; #20; end
      if (tries == 400) fail("in_ready stays low", 0, 1);
      #11 in_valid = 0; in_last = 1; in_data = ~data;
    end
  endtask

  // The frame in msg may leave from now on.
  task promise(input integer count);
    integer b;
    begin
      for (b = 0; b < count; b = b + 1) list[wanted + b] = {b == count - 1, msg[b]};
      wanted = wanted + count;
      frames = frames + 1;
    end
  endtask

  // Send msg[0..count-1] and its CRC with some bits flipped. Pauses follow a pattern of their own.
  // The list grows only after the circuit took the last byte, so anything that leaves earlier is an error.
  task send(input integer count, input [7:0] flip, input gaps);
    integer b;
    reg [7:0] sum;
    begin
      sum = remainder(count);
      for (b = 0; b < count; b = b + 1) begin
        put(msg[b], 1'b0);
        if (gaps) #(20 * ((b * 5 + count) % 4));
      end
      put(sum ^ flip, 1'b1);
      if (count > 0 && count <= 16 && flip == 0) promise(count);
      else begin lost = lost + 1; refused = refused + 1; end
    end
  endtask

  task fill(input integer count, input [7:0] first);
    for (k = 0; k < count; k = k + 1) msg[k] = first + 8'd29 * k;
  endtask

  // The text 123456789, whose CRC is published: F4.
  task digits;
    for (k = 0; k < 9; k = k + 1) msg[k] = 8'h31 + k;
  endtask

  // Everything that was promised has come out, and nothing else follows.
  task settle;
    begin
      n = 0;
      while (seen < wanted && n < 4000) begin n = n + 1; #20; end
      #200;
      if (seen != wanted) fail("number of bytes", seen, wanted);
      if (dropped !== (lost > 255 ? 8'd255 : lost[7:0])) fail("dropped", dropped, lost);
      if (out_valid !== 1'b0) fail("out_valid at rest", out_valid, 0);
    end
  endtask

  task cleared;
    begin
      if (out_valid !== 1'b0) fail("out_valid in reset", out_valid, 0);
      if (in_ready !== 1'b1) fail("in_ready in reset", in_ready, 1);
      if (dropped !== 8'd0) fail("dropped in reset", dropped, 0);
    end
  endtask

  // A reset that starts and ends between two rising edges. It has to work without the clock.
  // What was still inside is gone, and so is the count.
  task pulse;
    begin
      #12 rst_n = 0; stalled = 0;
      #7 cleared;
      #1 rst_n = 1;
      for (k = seen; k < wanted; k = k + 1) if (list[k][8]) erased = erased + 1;
      seen = wanted; lost = 0;
    end
  endtask

  initial begin
    clk = 0; rst_n = 1; in_valid = 0; in_last = 0; in_data = 0; out_ready = 0; pace = 0; lfsr = 32'h1D872B41; coin = 32'h5EED0017;
    wrong = 0; seen = 0; wanted = 0; lost = 0; frames = 0; arrived = 0; refused = 0; erased = 0; stalled = 0; waited = 0;
    #5 rst_n = 0; #94 cleared; #1 rst_n = 1; #100;

    // The published check value of this CRC, and the same bytes as the start of a longer frame.
    digits;
    if (remainder(9) !== 8'hF4) fail("CRC of the testbench", remainder(9), 8'hF4);
    send(9, 0, 0); settle;
    msg[9] = 8'hF4; msg[10] = 8'h41; msg[11] = 8'h42; send(12, 0, 0); settle;

    // The shortest and the longest frame, one byte too many, far too many, and a CRC without data.
    fill(1, 8'h00); send(1, 0, 0); settle;
    fill(1, 8'hA7); send(1, 0, 0); settle;
    fill(16, 8'h11); send(16, 0, 0); settle;
    fill(17, 8'h23); send(17, 0, 0); settle;
    fill(40, 8'h35); send(40, 0, 0); settle;
    send(0, 0, 0); settle;
    fill(5, 8'h47); send(5, 0, 0); settle;

    // Damaged frames of several lengths. A good frame after a damaged one is intact.
    for (i = 0; i < 8; i = i + 1) begin
      fill(3 + i, 8'h50 + i); send(3 + i, 8'h01 << i, 0);
      fill(4, 8'h90 + i); send(4, 0, 0);
    end
    settle;

    // Nothing leaves before the CRC arrives.
    fill(6, 8'h61);
    for (i = 0; i < 6; i = i + 1) put(msg[i], 1'b0);
    #400 if (out_valid !== 1'b0) fail("a byte before its CRC", out_valid, 0);
    put(remainder(6), 1'b1); promise(6); settle;

    // The receiver sleeps: a released frame stays while damaged ones come and go behind it.
    pace = 1; #40;
    fill(7, 8'h72); send(7, 0, 0);
    fill(6, 8'h83); send(6, 8'h10, 0);
    fill(8, 8'h94); send(8, 0, 0);
    if (seen + 15 != wanted) fail("bytes while asleep", seen, wanted - 15);
    pace = 0; settle;

    // A frame that has to wait for room, but fits once the receiver wakes up.
    pace = 1; #40;
    fill(12, 8'hA5); send(12, 0, 0);
    fork
      begin fill(10, 8'hB6); send(10, 0, 0); end
      begin #1500; if (in_ready !== 1'b0) fail("in_ready with no room", in_ready, 0); pace = 2; end
    join
    settle;

    // Reset with a released frame waiting behind a sleeping receiver and an open one that fills the rest.
    pace = 1; #40;
    fill(4, 8'hC7); send(4, 0, 0);
    for (i = 0; i < 13; i = i + 1) put(8'h12 + i, 1'b0);
    #20 if (in_ready !== 1'b0 || out_valid !== 1'b1 || dropped === 8'd0) fail("state before reset", {in_ready, out_valid, dropped}, {2'b01, lost[7:0]});
    pulse; pace = 0; #40;
    fill(5, 8'hD8); send(5, 0, 0); settle;

    // Reset inside a frame that is too long. The next one is not part of it.
    for (i = 0; i < 20; i = i + 1) put(8'h21 + i, 1'b0);
    pulse;
    fill(5, 8'hE9); send(5, 0, 0); settle;

    // Reset after one zero byte. The CRC alone that follows has no data.
    put(8'h00, 1'b0);
    pulse;
    send(0, 0, 0); settle;

    // Reset while a frame is leaving. The rest of it never comes.
    fill(16, 8'hFA); send(16, 0, 0); #80;
    if (seen + 16 <= wanted || seen >= wanted) fail("no frame is leaving", wanted - seen, 1);
    pulse;
    fill(5, 8'h0B); send(5, 0, 0); settle;

    // Many frames of mixed length and quality, with pauses on both sides.
    for (i = 0; i < 300; i = i + 1) begin
      pace = i % 3 == 0 ? 0 : 2;
      lfsr = shuffled(lfsr); kind = lfsr[14:12];
      n = kind == 0 ? 17 + lfsr[18:16] : 1 + lfsr[19:16];
      for (k = 0; k < n; k = k + 1) begin lfsr = shuffled(lfsr); msg[k] = lfsr[23:16]; end
      send(n, kind == 1 ? 8'h01 << lfsr[22:20] : 8'h00, lfsr[24]);
    end
    pace = 0; settle;

    // One reference frame with each of its 72 data bits wrong in turn.
    pulse;
    for (i = 0; i < 72; i = i + 1) begin
      digits; msg[i / 8] = msg[i / 8] ^ (8'h01 << (i % 8));
      send(9, remainder(9) ^ 8'hF4, 0); settle;
    end
    digits; send(9, 0, 0); settle;

    // The same frame with each of the 255 wrong values of its CRC. The counter shows every one of them.
    pulse;
    for (i = 1; i < 256; i = i + 1) begin send(9, i[7:0], 0); settle; end
    send(9, 0, 0); settle;

    // The counter stops at 255 and does not start again.
    for (i = 0; i < 5; i = i + 1) begin send(0, 0, 0); settle; end

    if (arrived + erased != frames) fail("whole frames", arrived, frames - erased);
    // One checked outcome per submitted frame, including the two lost to reset.
    // Keep the plan fixed so a shorter stimulus or an early finish cannot pass.
    if (wrong == 0 && arrived == 250 && refused == 419 && erased == 2)
      $display("SILICO_RESULT PASS %0d/671", arrived + refused + erased);
    else begin
      if (wrong == 0) $display("Unexpected frame totals %0d %0d %0d", arrived, refused, erased);
      $display("FAIL: %0d checks", wrong);
      $display("SILICO_RESULT FAIL");
    end
    $finish;
  end

  initial begin
    #5000000 $display("FAIL: time limit");
    $display("SILICO_RESULT FAIL");
    $finish;
  end
endmodule
