// starting values in an initial block, no reset
module init_block(input clk, input d, output reg q, output reg seen);
  initial begin
    q = 1'b0;
    seen = 1'b0;
  end
  always @(posedge clk) begin
    q <= d;
    if (d) seen <= 1'b1;
  end
endmodule
