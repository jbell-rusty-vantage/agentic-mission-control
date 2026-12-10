**Latest stable Temporal Go SDK: v1.53.0.** GitHub's "latest release" page resolves to it: https://github.com/temporalio/sdk-go/releases/latest

**Notable change:** it adds experimental time skipping (v2) for workflows and schedules. A test can advance an execution's virtual clock instead of waiting out its timers. Each execution has its own clock. It needs a Temporal Server with time skipping enabled, for example via `timeskipping.StartDevServer`. https://github.com/temporalio/sdk-go/releases/latest

It also adds experimental Nexus APIs, such as `temporalnexus.StartUpdateWithStartWorkflow`. https://github.com/temporalio/sdk-go/releases/latest

**Caveat:** the main releases list page, fetched separately, showed v1.52.0 as the newest core SDK release. That page may be stale or cached. https://github.com/temporalio/sdk-go/releases

I did not confirm the v1.53.0 release date.