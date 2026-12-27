// synchronous reset, active low
module sync_low(input clk, input resetn, input [1:0] d, output reg [1:0] q, output reg v);
  always @(posedge clk) begin
    v <= resetn;
    if (!resetn) q <= 2'b01;
    else if (d > q) q <= d;
  end
endmodule
