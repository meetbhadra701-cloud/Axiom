// a register that reaches no output
module dead(input clk, input rst, input a, output reg q);
  reg [1:0] unused;
  always @(posedge clk) begin
    if (rst) begin q <= 1'b0; unused <= 2'd0; end
    else begin q <= a; unused <= unused + 2'd1; end
  end
endmodule
