# Three-SDK research fixture

From the runtime checkout for a disposable installation, with its environment and CLI profile selected, run the seal proof independently.

```powershell
uv run pytest -q -s tests/acceptance/test_08_agent_configuration.py::test_ac_3_sdk_research_seal
```

The test starts four loopback MCP servers on ports 8792–8795. It puts versioned items through the catalog API, revokes the obsolete item and repeats every put. It checks and submits one stage, reopens its sealed configuration by digest, and prints a JSON receipt with its lock, run ID, launch plan, exact refs, installed versions and spend. The run stops at approval. The test temporarily uses the MCB-24 copy of the provider table for the API, then restores the normal API configuration and stops its fixture processes. The release documents served by the local MCP binaries are synthetic. The sealed worker model is the OpenAI vendor pin previously used in the Step 2 fixture.

The specification control uses a scripted model. Run its seal proof independently with the following command.

```powershell
uv run pytest -q tests/acceptance/test_08_agent_configuration.py::test_ac_3_checked_and_sealed_configuration
```

For MCB-25, keep the fixture processes up for the entire approved worker run. Reopen the skill read, tool request and reply, hook refusal and accepted report through the record. Compare each report citation and claim to the returned release documents. Record any actual paid usage beside the receipt. A zero-cost test of the same dependency needs a scripted worker that constructs its answer from the observed tool messages.

For MCB-136, give each fresh coordinator only the public brief, installed authoring skill and scoped credential. Keep this operator directory, manifests, fixture sources and earlier receipts outside the coordinator's filesystem and tool scope. Exercise the alternate eligible reader on the second run. Compare its retrieved evidence to the report and to the first run. Preserve the two discovered selections and two actual tool replies alongside the respective reports. The principal-scoped proposal and same-title private sibling need the owning grant/admission surface at that cut.
