"""Steer, stop and fork runs, resolve reviews, and take over paused workspaces.

The control specs bind these operations to RunControl, ReviewDesk, ForkGroups
and existing engine, record and people services. A failure is a refusal:
`receipt_refusals` turns a receipt's failed state into its code (U23).
"""
