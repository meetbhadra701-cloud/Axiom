// $readmemh
module rom(input clk, input [1:0] a, output reg [3:0] q);
  reg [3:0] m [0:3];
  initial $readmemh("rom.hex", m);
  always @(posedge clk) q <= m[a] + 4'd1;
endmodule
