"""Steer, stop and fork runs, resolve reviews, and take over paused workspaces.

The control specs bind these operations to RunControl, ReviewDesk, ForkGroups
and existing engine, record and people services. Most expected failures are
receipt states. A stop request for an invisible run returns a refusal.
"""
