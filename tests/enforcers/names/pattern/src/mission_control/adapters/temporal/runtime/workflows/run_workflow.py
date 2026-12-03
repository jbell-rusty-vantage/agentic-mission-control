"""A planted violation of names.pattern: a workflow type with no mc. prefix and no version."""

from temporalio import workflow


@workflow.defn(name="run")
class RunWorkflow:
    """The type must be mc.<what>.v<n>, such as mc.run.v2."""
