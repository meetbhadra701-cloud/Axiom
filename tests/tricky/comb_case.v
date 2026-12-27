// casez, no clock
module comb_case(input [2:0] a, input b, output reg [1:0] y, output reg o);
  always @(*) begin
    y = 2'd0; o = 1'b0;
    casez (a)
      3'b1??: y = 2'd3;
      3'b01?: y = b ? 2'd2 : 2'd1;
      3'b001: o = 1'b1;
      default: ;
    endcase
  end
endmodule
