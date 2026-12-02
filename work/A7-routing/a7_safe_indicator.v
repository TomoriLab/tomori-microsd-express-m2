// A7 managed-removal indicator. Inputs synchronous to clk and qualified externally.
// slot_command_valid must stay low through reset/expander configuration.
// rail monitors use independent always-on comparators and the card-side nodes.
// Assertion of a fault or upstream reset invalidates the current removal transaction.
module a7_safe_indicator(
 input wire clk, reset_n, slot_command_valid, managed_mode_verified, card_present, fault,
 input wire eject_press, host_power_enable, perst_asserted, refclk_isolated,
 input wire rail18_discharged, rail33_discharged,
 output wire safe_led
);
 localparam IDLE=2'd0, REQUESTED=2'd1, DRAIN=2'd2;
 reg [1:0] state;
 reg previous_power;
 always @(posedge clk or negedge reset_n) begin
   if (!reset_n) begin
     state <= IDLE;
     previous_power <= 1'b0;
   end else begin
     previous_power <= host_power_enable;
     if (!card_present || fault || !slot_command_valid || !managed_mode_verified)
       state <= IDLE;
     else case (state)
       IDLE: if (eject_press && host_power_enable) state <= REQUESTED;
       REQUESTED: if (previous_power && !host_power_enable) state <= DRAIN;
                  else if (eject_press) state <= IDLE;
       DRAIN: if (host_power_enable) state <= IDLE;
       default: state <= IDLE;
     endcase
   end
 end
 assign safe_led = reset_n && slot_command_valid && managed_mode_verified && card_present && !fault &&
                   state == DRAIN && !host_power_enable && perst_asserted &&
                   refclk_isolated && rail18_discharged && rail33_discharged;
endmodule

