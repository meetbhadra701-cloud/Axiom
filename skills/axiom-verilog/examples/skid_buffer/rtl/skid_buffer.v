// skid_buffer.v: two-entry valid/ready buffer with registered s_ready.
`default_nettype none

module skid_buffer #(
    parameter WIDTH = 8
) (
    input  wire             clk,
    input  wire             rst,
    input  wire             s_valid,
    output wire             s_ready,
    input  wire [WIDTH-1:0] s_data,
    output reg              m_valid,
    input  wire             m_ready,
    output reg  [WIDTH-1:0] m_data
);

    reg             skid_valid;
    reg [WIDTH-1:0] skid_data;

    assign s_ready = !skid_valid;

    wire take = s_valid && s_ready;       // a word comes in
    wire open = !m_valid || m_ready;      // the output register is free after this edge

    always @(posedge clk) begin
        if (rst) begin
            m_valid    <= 1'b0;
            m_data     <= {WIDTH{1'b0}};
            skid_valid <= 1'b0;
            skid_data  <= {WIDTH{1'b0}};
        end else if (open) begin
            // Oldest word first: the skid register, then the input.
            m_valid    <= skid_valid || take;
            skid_valid <= 1'b0;
            if (skid_valid)
                m_data <= skid_data;
            else if (take)
                m_data <= s_data;
        end else if (take) begin
            skid_valid <= 1'b1;
            skid_data  <= s_data;
        end
    end

endmodule

`default_nettype wire
