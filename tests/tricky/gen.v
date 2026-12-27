// a generate loop, one driver per bit
module gen #(parameter N = 3, parameter INV = 1) (input clk, input rst, input d, output q);
  wire [N:0] s;
  assign s[0] = d;
  genvar i;
  generate
    for (i = 0; i < N; i = i + 1) begin : g
      reg r;
      always @(posedge clk) if (rst) r <= 1'b0; else r <= s[i];
      assign s[i+1] = r;
    end
    if (INV) begin : inv
      assign q = !s[N];
    end else begin : noinv
      assign q = s[N];
    end
  endgenerate
endmodule
