"""Pure engine refusals (05 §7)."""


class SchedulerVersionUnserved(ValueError):
    """The run was sealed with a scheduler this release cannot serve."""


class NotBuilt(ValueError):
    """This scheduler version does not implement the named feature."""


class PlanError(ValueError):
    """The admitted unit has a binding that cannot be sealed."""
