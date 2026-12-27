// no reset and no starting values
module uninit(input clk, input en, input d, output reg q, output reg [1:0] c);
always @(posedge clk) begin
  if (en) q <= d;
  c <= c + 2'd1;
end
endmodule
