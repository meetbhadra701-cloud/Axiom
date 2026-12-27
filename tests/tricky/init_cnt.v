// a starting value and no reset
module init_cnt(input clk, input en, output [3:0] y);
  reg [3:0] c = 4'd0;
  always @(posedge clk) if (en) c <= c + 4'd1;
  assign y = c;
endmodule
