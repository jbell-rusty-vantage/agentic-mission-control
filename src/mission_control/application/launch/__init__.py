"""Seal a composed workflow, record a person's approval, and start the approved run.

launch_surface declares the operations. launch_handlers binds them to the shared LaunchGate.
The gate reads and writes launch_rows, builds launch_refusals, and puts the sealed configuration
in custody through seal_preparation.

The gate returns its expected refusals directly. Submit can return several, in compiler order.
A service exception that escapes the gate produces INTERNAL_ERROR at the dispatcher.
The engine imports the row types independently of the handlers.
"""
