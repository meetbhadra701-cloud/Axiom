// a latch
module latch(input g, input d, output reg q);
  always @(*) if (g) q = d;
endmodule
