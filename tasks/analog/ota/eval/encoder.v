// Thermometer-to-binary encoder with an explicit invalid-code flag.
module encoder(input wire [6:0] therm, output reg [2:0] code, output reg invalid);
    integer i;
    always @* begin
        invalid = 0;
        code = 0;
        for (i=0; i<7; i=i+1) begin
            if (therm[i]) code = code + 1;
            if (i>0 && therm[i] && !therm[i-1]) invalid = 1;
        end
    end
endmodule

module bench;
    reg [6:0] samples [0:160];
    reg [6:0] therm;
    wire [2:0] code;
    wire invalid;
    integer i;
    encoder dut(therm,code,invalid);
    initial begin
        $readmemb("therm.mem",samples);
        for (i=0; i<=160; i=i+1) begin
            therm = samples[i];
            #1;
            if (invalid !== 0 || (^code) === 1'bx) $fatal(1,"Invalid thermometer word");
            $display("%d",code);
        end
    end
endmodule
