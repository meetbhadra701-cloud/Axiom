// a counter that needs 5000 cycles
module deep(input clk, input rst, input en, output reg hit);
  reg [12:0] c;
  always @(posedge clk)
    if (rst) begin c <= 13'd0; hit <= 1'b0; end
    else begin
      if (en) c <= c + 13'd1; else c <= 13'd0;
      hit <= (c >= 13'd5000);
    end
endmodule
