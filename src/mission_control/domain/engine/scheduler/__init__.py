"""Pure scheduling over a compiled GraphIR (05 §§7.2–7.5).

Construct scheduler.Scheduler with 03's expression evaluator and pass a RunState and TickInputs
to step. The projection includes every decision from this tick. seal_plan reads that projection
at admission. Settlement, admission and run acceptance remain separate decisions.
"""
