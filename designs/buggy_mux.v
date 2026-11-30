// Multiplexeur 4 vers 1 avec deux erreurs volontaires :
//  - le cas sel = 2'b11 est oublié (latch inféré)
//  - le signal "unused" est déclaré mais jamais piloté
module buggy_mux (
    input  wire [3:0] d,
    input  wire [1:0] sel,
    output reg        y,
    output wire       unused
);
    always @(*) begin
        case (sel)
            2'b00: y = d[0];
            2'b01: y = d[1];
            2'b10: y = d[2];
        endcase
    end
endmodule
