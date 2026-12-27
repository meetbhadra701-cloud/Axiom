// a gated clock
module gated(input clk, input rst, input en, input d, output reg q);
  wire gclk = clk & en;
  always @(posedge gclk) if (rst) q <= 1'b0; else q <= d;
endmodule
