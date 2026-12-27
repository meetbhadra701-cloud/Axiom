// signed arithmetic
module smul(input clk, input rst, input signed [2:0] a, input signed [2:0] b, output reg signed [5:0] p, output s);
  wire signed [5:0] f = a * b;
  always @(posedge clk) if (rst) p <= 6'sd0; else p <= f;
  assign s = (p < 6'sd0);
endmodule
