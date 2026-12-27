// a tristate output
module tribuf(input oe, input d, output y, output e);
  assign y = oe ? d : 1'bz;
  assign e = !oe;
endmodule
