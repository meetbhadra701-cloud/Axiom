// asynchronous reset, active low
module async_low(input clk, input rst_n, input en, output reg [2:0] q, output z);
  always @(posedge clk or negedge rst_n)
    if (!rst_n) q <= 3'd5;
    else if (en) q <= (q == 3'd6) ? 3'd0 : q + 3'd1;
  assign z = (q == 3'd0);
endmodule
