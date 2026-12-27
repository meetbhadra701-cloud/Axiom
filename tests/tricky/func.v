// a function with a loop
module func(input [7:0] a, input [2:0] sh, output [7:0] y, output [3:0] n);
function [3:0] ones; input [7:0] v; integer i; begin ones = 4'd0; for (i=0;i<8;i=i+1) ones = ones + v[i]; end endfunction
assign n = ones(a); assign y = (a << sh) | (a >> (4'd8 - sh));
endmodule
