# Retrieval testing during a commit review

You are the reviewer for this commit. Retrieve the smallest context needed to check each changed claim or behavior.

1. Start with the checkout's AGENTS.md and the commit's Refs and Decisions trailers. For an MCB issue, use `./dev context MCB-<n>` when available in the reviewed checkout. Follow the applicable acceptance criterion and interview answer with `./dev why <id>` or read their cited sources directly. Verify that the sources apply to the reviewed revision. State which source is missing if a link cannot be followed.
2. Follow the affected operation from its maintained entry point to its implementation. For a changed document, check the specific example, path or claim. For a test finding, locate the runnable test and the assertion that would expose the defect.
3. Give separate credit for finding a source, locating an executable and running it with the expected observation. Record the relevant source or command and its outcome beside the finding. Use the review's existing scope, permissions, report format and edit limits.

Use this procedure within the current reviewer session. A blind startup score requires a separately requested fresh-session evaluation; the automated hook does not launch a nested coding agent.
