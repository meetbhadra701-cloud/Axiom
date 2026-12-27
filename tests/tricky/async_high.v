// asynchronous reset, active high
module async_high(input clk, input arst, input a, input b, output reg q);
  always @(posedge clk or posedge arst)
    if (arst) q <= 1'b1;
    else q <= a & ~b | q & b;
endmodule
