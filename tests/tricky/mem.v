// a memory without a reset
module mem(input clk, input rst, input we, input [1:0] wa, input [1:0] ra, input [1:0] d, output reg [1:0] q);
  reg [1:0] m [0:3];
  always @(posedge clk) begin
    if (we) m[wa] <= d;
    if (rst) q <= 2'd0; else q <= m[ra];
  end
endmodule
