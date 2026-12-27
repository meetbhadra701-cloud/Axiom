// a submodule in the same file
module multi(input clk, input rst, input d, output q);
  wire t;
  sub u(.clk(clk), .rst(rst), .d(d), .q(t));
  assign q = t && 1'b1;
endmodule
module sub(input clk, input rst, input d, output reg q);
  always @(posedge clk) if (rst) q <= 1'b0; else q <= d;
endmodule
