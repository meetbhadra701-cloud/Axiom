// two clocks
module twoclk(input clk, input clk_b, input rst, input d, output reg q);
  reg m;
  always @(posedge clk) if (rst) m <= 1'b0; else m <= d;
  always @(posedge clk_b) if (rst) q <= 1'b0; else q <= m;
endmodule
