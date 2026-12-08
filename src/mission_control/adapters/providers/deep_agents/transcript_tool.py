"""The condense role's paged read over the sealed source transcript."""

from langchain_core.tools import StructuredTool, ToolException

from mission_control.adapters.providers.deep_agents.run_context import CURRENT_RUN


async def read_source_transcript(offset: int = 0) -> str:
    """Open one page of recorded public tool responses within the source and recipient grant."""
    view = getattr(CURRENT_RUN.get().ctx, "handoff", None)
    if view is None:
        raise ToolException("This session has no source transcript grant.")
    try:
        return str(view.page(offset))
    except ValueError as error:
        raise ToolException(str(error)) from error


def transcript_tool() -> StructuredTool:
    return StructuredTool.from_function(coroutine=read_source_transcript, handle_tool_error=True)
