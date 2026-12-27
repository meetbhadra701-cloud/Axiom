// a register with neither a reset nor a starting value
module xs(input clk, input rst, input ld, input d, output reg q, output reg r);
  always @(posedge clk) begin
    if (ld) q <= d;
    if (rst) r <= 1'b0; else r <= q | r;
  end
endmodule
