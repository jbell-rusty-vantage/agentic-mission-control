# The Stage Graph runtime: questions, recommendations and proposal

<a id="q-scheduler"></a>
### C. The scheduler

| # | Question | Options | Recommendation and why |
| --- | --- | --- | --- |
| EX-7 | How do scheduler changes reach running workflows? | (a) at once; (b) a semantics version in the sealed configuration, old versions kept until unused. A change of meaning is in the stable part, so a person sees it before a schedule takes it. A fix that changes no decision, shown by replaying recorded ticks, moves like any patch version | **b.** SD-59 for the engine itself, and it fits what a standing approval already lets move |
