// a 16-bit multiplier
module wide(input clk, input rst, input [15:0] a, input [15:0] b, output reg [31:0] p, output reg eq);
  always @(posedge clk) if (rst) begin p <= 32'd0; eq <= 1'b0; end else begin p <= a * b; eq <= (a == 16'hBEEF); end
endmodule
