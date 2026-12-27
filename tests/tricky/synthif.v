// code that only synthesis sees
module synthif(input clk, input rst, input [3:0] a, output reg [3:0] y);
`ifdef SYNTHESIS
wire [3:0] n = a + 4'd1;
`else
wire [3:0] n = 4'd1 + a;
`endif
always @(posedge clk) if (rst) y <= 4'd0; else y <= n;
endmodule
