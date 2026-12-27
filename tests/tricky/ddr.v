// both clock edges
module ddr(input clk, input rst, input d, output q);
  reg p, n;
  always @(posedge clk) if (rst) p <= 1'b0; else p <= d;
  always @(negedge clk) if (rst) n <= 1'b0; else n <= p;
  assign q = p & !n;
endmodule
