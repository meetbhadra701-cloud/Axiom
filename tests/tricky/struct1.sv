// a packed struct
module struct1(input logic clk, input logic rst, input logic [3:0] d, output logic [3:0] q);
  typedef struct packed { logic [1:0] hi; logic [1:0] lo; } p_t;
  p_t r;
  always_ff @(posedge clk) if (rst) r <= '0; else begin r.hi <= d[1:0]; r.lo <= d[3:2] ^ 2'b01; end
  assign q = r;
endmodule
