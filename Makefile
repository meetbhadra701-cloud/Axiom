# Axiom library: run the tests and checks on the example modules.
#
#   make list            every module
#   make sim DUT=fifo    run one module's tests
#   make verify DUT=fifo tests, build check and planted faults, with a report
#   make all-sim         run the tests of every module
#   make all-verify      verify every module (a few minutes)
#   make cross-check     check Axiom's verdicts by plain simulation (a few minutes)
#
# Needs Python 3.9+, Icarus Verilog, Yosys and cocotb 2.x: make doctor

DUT    ?= counter
PYTHON ?= python3
AXIOM   = $(PYTHON) skills/axiom-verilog/scripts/axiom.py
MODULES = $(sort $(basename $(notdir $(wildcard rtl/*.v))))

# uart_tx is simulated with a short bit time. The default is 868 clocks per bit.
OPTS_uart_tx = -P CLKS_PER_BIT=4 -P CLKDIV_W=2

.PHONY: list doctor sim verify all-sim all-verify self-test cross-check
sim:
	@$(AXIOM) sim $(DUT) $(OPTS_$(DUT))
verify:
	@$(AXIOM) verify $(DUT) --all $(OPTS_$(DUT))
list:
	@echo $(MODULES)
doctor:
	@$(AXIOM) doctor
all-sim:
	@$(foreach m,$(MODULES),$(AXIOM) sim $(m) $(OPTS_$(m)) &&) echo "all $(words $(MODULES)) modules pass"
all-verify:
	@$(foreach m,$(MODULES),$(AXIOM) verify $(m) --all $(OPTS_$(m)) &&) echo "all $(words $(MODULES)) modules verified"
self-test:
	@$(PYTHON) tests/test_axiom.py
cross-check:
	@$(PYTHON) tests/cross_check.py
