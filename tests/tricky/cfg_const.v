// a register that is only ever reset
module cfg_const(input clk, input rst, input d, output reg q, output reg cfg);
  always @(posedge clk)
    if (rst) begin
      q <= 1'b0;
      cfg <= 1'b0;
    end else q <= d;
endmodule
