// parameters set from outside (run with -P W=7 -P INIT=100)
module params #(parameter W=4, parameter [W-1:0] INIT=3)(input clk, input rst, input [W-1:0] a, output reg [W-1:0] y);
always @(posedge clk) if (rst) y <= INIT; else if (a > y) y <= a; else y <= y - 1'b1;
endmodule
