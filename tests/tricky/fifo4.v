// pointers with a wrap bit
module fifo4(input clk, input rst_n, input wr, input rd, input [3:0] din, output [3:0] dout, output full, output empty);
reg [3:0] m [0:3]; reg [2:0] w, r;
assign empty = (w == r); assign full = (w[1:0] == r[1:0]) && (w[2] != r[2]);
assign dout = empty ? 4'd0 : m[r[1:0]];
always @(posedge clk or negedge rst_n) if (!rst_n) begin w <= 3'd0; r <= 3'd0; end
else begin if (wr && !full) begin m[w[1:0]] <= din; w <= w + 3'd1; end if (rd && !empty) r <= r + 3'd1; end
endmodule
