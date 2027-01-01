// SPDX-License-Identifier: Apache-2.0
// A version with one mistake, to see the testbench catch it. Do not use it.
// The bytes of a damaged frame stay in the buffer and leave with the next good one.
//
// Frame guard: a buffer that only lets complete, undamaged frames through.
//
// Bytes arrive with in_valid and in_ready. A frame is 1 to 16 data bytes followed by one CRC-8
// byte (polynomial x^8 + x^2 + x + 1, start value 0, no final inversion), which carries in_last.
// The data waits in the buffer until that byte arrives. When it matches, the whole frame is
// released at once, without its CRC. When it does not match, when there is no data or when the
// frame cannot fit, nothing of it leaves and dropped counts one more, up to 255.
//
// rst_n clears the control registers at once. Release it in step with clk.
module frame_guard (
  input            clk, rst_n,
  input            in_valid, in_last,
  input      [7:0] in_data,
  output           in_ready,
  output           out_valid, out_last,
  output     [7:0] out_data,
  input            out_ready,
  output reg [7:0] dropped
);
  // The pointers have one more bit than the address, so full and empty look different.
  // Bytes from rd up to commit are released, and bytes from commit up to wr belong to the open frame.
  reg [8:0] mem [0:15];
  reg [4:0] rd, wr, commit;
  // The newest data byte waits here, because only the next byte says whether it was the last one.
  reg [7:0] held, crc;
  reg       holding, skip;

  function [7:0] crc_next(input [7:0] now, input [7:0] data);
    integer i;
    begin
      crc_next = now ^ data;
      for (i = 0; i < 8; i = i + 1)
        crc_next = crc_next[7] ? {crc_next[6:0], 1'b0} ^ 8'h07 : {crc_next[6:0], 1'b0};
    end
  endfunction

  wire       full   = wr[3:0] == rd[3:0] && wr[4] != rd[4];
  wire       stuck  = full && holding && !skip;
  // The open frame fills the buffer alone. Waiting would never make room.
  wire       giveup = stuck && commit == rd;
  wire       take   = in_valid && in_ready;
  wire [7:0] check  = crc_next(crc, in_data);
  wire       good   = holding && !skip && check == 8'h00;
  wire       store  = take && holding && !skip && (!in_last || good);

  assign in_ready  = !stuck;
  assign out_valid = rd != commit;
  assign {out_last, out_data} = mem[rd[3:0]];

  // The buffer needs no reset: a place is read only after it was written.
  always @(posedge clk)
    if (store) mem[wr[3:0]] <= {in_last, held};

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      rd <= 0; wr <= 0; commit <= 0; held <= 0; crc <= 0; holding <= 0; skip <= 0; dropped <= 0;
    end else begin
      if (out_valid && out_ready) rd <= rd + 5'd1;
      if (giveup) skip <= 1;
      else if (take && in_last) begin
        crc <= 0; holding <= 0; skip <= 0;
        if (good) begin wr <= wr + 5'd1; commit <= wr + 5'd1; end
        else begin
          // WRONG ON PURPOSE: wr should go back to commit here.
          if (dropped != 8'hFF) dropped <= dropped + 8'd1;
        end
      end else if (take && !skip) begin
        crc <= check; held <= in_data; holding <= 1;
        if (holding) wr <= wr + 5'd1;
      end
    end
endmodule
