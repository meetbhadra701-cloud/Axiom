// an enum state machine
module fsm3(input logic clk, input logic rst, input logic go, input logic stop, output logic busy, output logic done);
typedef enum logic [1:0] {IDLE, RUN, FIN} st_t; st_t s, n;
always_ff @(posedge clk) if (rst) s <= IDLE; else s <= n;
always_comb begin n = s; busy = 1'b0; done = 1'b0;
unique case (s) IDLE: if (go) n = RUN; RUN: begin busy = 1'b1; if (stop && !go) n = FIN; end FIN: begin done = 1'b1; n = IDLE; end default: n = IDLE; endcase end
endmodule
