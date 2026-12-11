"""Steer and stop runs, answer stage decisions and handle checkpoint reviews.

The control specs bind these operations to existing engine and record services,
RunControl and ReviewDesk. Most expected failures are receipt states. A stop
request for an invisible run returns a refusal.
"""
