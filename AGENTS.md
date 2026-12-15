# AGENTS.md

## 1. Working Principles

Deliver the requested outcome, not merely a plausible implementation.

You own the technical approach. Choose the architecture, algorithms,
tools, and execution strategy based on the task and available evidence.

Prefer solutions that satisfy the requirements with the least unnecessary
complexity. Do not introduce abstractions, dependencies, or infrastructure
without a concrete benefit.

Follow existing project conventions unless changing them is part of the task.

Make reasonable, reversible decisions independently. Ask for clarification
only when ambiguity materially affects correctness, scope, cost, or safety.

Do not silently reduce the requested scope.

## 2. Repository Structure

Use the following directory layout. Create directories only when needed.

```text
.
├── AGENTS.md
├── README.md
├── .gitignore
├── pyproject.toml
│
├── src/
│   ├── models/
│   ├── training/
│   ├── inference/
│   ├── preprocessing/
│   ├── evaluation/
│   ├── benchmarks/
│   ├── experiments/
│   ├── cli/
│   └── utils/
│
├── data/
│   ├── raw/
│   ├── processed/
│   ├── train/
│   ├── validation/
│   └── test/
│
├── configs/
│   ├── models/
│   ├── training/
│   └── experiments/
│
├── logs/
│   ├── implementation/
│   ├── benchmarks/
│   ├── models/
│   ├── training/
│   └── errors/
│
├── benchmarks/
│   ├── baselines/
│   ├── results/
│   └── reports/
│
├── experiments/
├── checkpoints/
├── submissions/
├── tests/
├── notebooks/
│
├── artifacts/
│   ├── figures/
│   └── reports/
│
└── docs/
    ├── REQUIREMENTS.md
    ├── ARCHITECTURE.md
    ├── IMPLEMENTATION_PLAN.md
    ├── PROGRESS.md
    ├── RESEARCH.md
    └── EXPERIMENTS.md
```

### Directory conventions

- `src/`: All project implementation, including executable scripts,
  training, inference, evaluation, and benchmark code.
- `tests/`: Automated tests and test fixtures.
- `notebooks/`: Exploration and visualization. Reusable logic belongs in `src/`.
- `data/`: Datasets separated by origin, processing stage, and split.
- `configs/`: Parameters that vary between runs or environments.
- `logs/`: Execution logs, diagnostics, and implementation history.
- `benchmarks/`: Baseline measurements, structured results, and comparisons.
- `experiments/`: Experiment records and summaries, not implementation code.
- `checkpoints/`: Model weights and resumable training states.
- `submissions/`: Competition submission files and associated metadata.
- `artifacts/`: Generated figures, reports, and other deliverables.
- `docs/`: Persistent project knowledge and design decisions.

Keep the repository root free of implementation scripts and generated outputs.
Do not create alternative directories for purposes already covered above.

Adapt internal module organization to the problem rather than forcing every
project to use every listed subdirectory.

## 3. Plan Before Implementation

Before changing implementation code, dependencies, or project behavior,
write or update `docs/IMPLEMENTATION_PLAN.md`.

Repository inspection, research, diagnostics, and requirement analysis
may be performed before writing the plan.

The plan should contain:

- Objective and relevant constraints.
- Proposed solution.
- Important files or components affected.
- Implementation milestones.
- Measurable acceptance criteria.
- Relevant verification or evaluation strategy.

Scale the plan to the task. A small change may need only a few lines.
A complex project requires enough detail to support implementation across
multiple sessions.

The plan must exist in the repository, not only in the conversation.

Once the plan is written, proceed directly with implementation unless
the user requested planning only or further authorization is required.

The plan is a living document, not a rigid execution script.
Revise it when new evidence materially changes the approach.

Read the active plan when resuming unfinished work. Preserve unrelated
unfinished tasks and relevant historical decisions.

## 4. Autonomous Execution

Choose the most effective execution strategy for the task.

Use tools, research, experiments, and subagents when they provide a
meaningful advantage. Delegation is optional, not a mandatory workflow.

Investigate the cause of failures instead of repeatedly applying similar
patches or hiding symptoms.

Reconsider an approach when evidence contradicts its assumptions.
Avoid reopening settled decisions without new evidence.

Continue toward the acceptance criteria rather than stopping after
planning, scaffolding, or partial implementation.

If blocked, identify the actual missing resource, dependency, permission,
or requirement. Complete independent work that remains possible.

Do not invent missing information to make progress appear successful.

## 5. Engineering Conventions

- Use the existing project's language, tooling, and dependency management.
- Keep reusable implementation logic in `src/`.
- Match the surrounding code's naming, typing, formatting, and documentation.
- Prefer existing shared functionality over duplicate implementations.
- Keep configuration separate from implementation where values need to vary.
- Validate data and assumptions at important system boundaries.
- Preserve existing behavior outside the requested scope.
- Do not use hardcoded answers, fabricated outputs, or fake implementations
  to satisfy tests or acceptance criteria.

Use automated checks to enforce important architectural and correctness
invariants where practical.

Do not add tests, abstractions, or documentation merely to satisfy a
generic checklist.

## 6. Verification and Completion

A task is complete when its acceptance criteria are satisfied and the
available evidence supports that conclusion.

Choose verification appropriate to the task:

- Automated tests for behavioral changes.
- Regression tests for bug fixes.
- Integration or end-to-end checks for system-level changes.
- Measurements for performance claims.
- Experimental evaluation for research hypotheses.
- Smoke tests for training and inference pipelines.

Run relevant checks against the implemented result. Use their actual
outputs to diagnose failures.

Avoid redundant checks that add no meaningful evidence.

Do not weaken tests, manipulate evaluation conditions, or change success
criteria merely to make an implementation appear correct.

Report unexecuted checks, failed checks, and unresolved limitations
explicitly. Distinguish verified outcomes from expectations.

## 7. Persistent Project Knowledge

The repository is the durable source of project context.

Maintain relevant documentation when information changes:

- `README.md`: Purpose, setup, and essential execution commands.
- `docs/REQUIREMENTS.md`: Project goals and constraints.
- `docs/ARCHITECTURE.md`: Important architectural decisions and interfaces.
- `docs/IMPLEMENTATION_PLAN.md`: Active implementation plan.
- `docs/PROGRESS.md`: Current state, unresolved work, and next actions.
- `docs/RESEARCH.md`: Research findings, references, and hypotheses.
- `docs/EXPERIMENTS.md`: Experiment index and important conclusions.

Do not duplicate information across multiple documents.

Documentation should help future agents resume work without reconstructing
the entire conversation.

For long-running tasks, persist meaningful progress at natural milestones,
including enough information to resume interrupted work.

When approaching an actual execution or context limit, leave a concise
handoff describing completed work, remaining work, and relevant evidence.

Keep project-specific instructions here or in appropriately scoped
instruction files. Store detailed procedures in dedicated documentation.

## 8. Logging and Run Organization

Store logs according to their purpose:

```text
logs/
├── implementation/<task_id>.md
├── benchmarks/<benchmark_name>/<run_id>.log
├── models/<model_name>/<run_id>.log
├── training/<model_name>/<run_id>.jsonl
└── errors/<run_id>.log
```

Use unique run identifiers. Related logs, metrics, configurations,
checkpoints, and submissions should share the same run identifier.

For significant implementation tasks, record decisions, deviations,
blockers, and verification outcomes.

For experiments and benchmark runs, capture enough information to
understand and reproduce the result:

- Execution command and configuration.
- Relevant hardware and software environment.
- Dataset and model versions.
- Git revision and relevant uncommitted changes.
- Metrics, execution status, and failures.

Use structured formats such as JSON, JSONL, or CSV for numerical results.

Do not log trivial implementation activity or unnecessary information.

Preserve historical results unless their removal is explicitly authorized.
Never record secrets or credentials in logs.

## 9. Research and Experimentation

Applies when working on scientific research, ML, or experimental systems.

Use evidence to guide decisions.

Consult relevant papers, implementations, or documentation when they can
improve the approach. Distinguish published results from original
hypotheses and unverified assumptions.

Establish meaningful baselines and evaluation criteria before claiming
improvements.

Design experiments that can distinguish between competing explanations.

Use controlled comparisons and ablations when they are necessary to
identify the source of an improvement.

Record informative negative results as well as successful results.

Do not claim novelty without investigating related work.
Do not claim experimental improvements without measured evidence.

Prefer the simplest experiment capable of testing the hypothesis before
committing substantial computational resources.

## 10. Data and Model Training

Applies when processing datasets or training models.

Preserve original data in `data/raw/`.

Keep training, validation, and test datasets separate. Prevent leakage
through preprocessing, feature construction, model selection, or evaluation.

Respect the project's evaluation protocol.

Before expensive training, establish that the pipeline is functional and
that its estimated resource requirements fit the available hardware.

Use small-scale experiments to detect issues with initialization, data,
loss functions, gradients, or checkpointing when appropriate.

Record the configuration and provenance required to reproduce training.

Store checkpoints in `checkpoints/` and training metrics in
`logs/training/`.

For long training runs, support recovery from checkpoints where practical.

Select models using the predefined evaluation metric rather than training
loss alone.

## 11. Benchmarking and Optimization

Applies when measuring or improving performance.

Define what is being optimized and preserve the required correctness
and quality constraints.

Use profiling or measurements to identify meaningful bottlenecks.

Compare against a baseline under equivalent conditions. Report differences
in hardware, precision, datasets, or evaluation methodology when relevant.

Use repeated measurements and report variability when noise materially
affects the conclusions.

Store:

- Baseline measurements in `benchmarks/baselines/`.
- Structured metrics in `benchmarks/results/`.
- Comparisons in `benchmarks/reports/`.
- Execution logs in `logs/benchmarks/`.

Never fabricate scores or optimize for a benchmark by violating the
actual task requirements.

## 12. Competition Submissions

Store submissions using:

```text
submissions/
└── <competition_name>/
    └── <run_id>/
        ├── submission.csv
        └── metadata.json
```

Use the file format required by the competition.

Metadata should associate the submission with its model, checkpoint,
configuration, dataset version, experiment, and validation score.

Record official leaderboard scores only when actually observed.

Validate submissions against the competition specification.

Preserve previous submissions for reproducibility and comparison.

Generating a submission does not authorize uploading it externally.

## 13. Resource Management

Respect actual computational, memory, storage, time, and monetary limits.

Choose methods appropriate to the available resources rather than imposing
arbitrary limits on reasoning, exploration, or implementation.

Do not launch expensive or irreversible operations outside the authorized
budget.

When resources are limited, prioritize experiments with high information
value and work that advances the acceptance criteria.

## 14. Repository Safety

Preserve unrelated user changes and existing experimental results.

Do not perform destructive Git operations, delete user data, expose
credentials, or publish changes without appropriate authorization.

Do not commit or push unless requested or permitted by the project workflow.

Maintain `.gitignore` for datasets, checkpoints, caches, virtual
environments, secrets, and large generated outputs.

Use `.gitkeep` for empty template directories that need to be tracked.

## 15. Final Report

When finishing a task, provide a concise report containing:

- What was implemented or discovered.
- Relevant verification and measured results.
- Remaining limitations or blockers, if any.
- Locations of important generated artifacts.

Do not describe incomplete or unverified work as successful.

## 16. Maintaining These Instructions

Treat this file as an evolving engineering interface.

Keep instructions specific, actionable, and relevant across projects.

Do not accumulate rules that merely compensate for hypothetical
model failures.

When recurring failures reveal a genuine need for additional guidance,
prefer a narrowly scoped instruction, automated check, or better tool.

Remove obsolete instructions when they no longer improve outcomes.

Do not modify AGENTS.md merely to make the current implementation comply.

## 17. Planning of work

## Multi-Agent Collaboration

The `plans/` directory is the persistent communication interface
between agents, models, CLI tools, and independent sessions.

### Structure

plans/
├── MASTER_PLAN.md
├── pending/
├── in_progress/
├── completed/
├── blocked/
└── reviews/

### Task Creation

When preparing work for another agent, create a Markdown task file
in `plans/pending/`.

Each task should specify:

- Unique task identifier and descriptive title.
- Objective and relevant context.
- Requirements and constraints.
- Relevant source files and documentation.
- Dependencies on other tasks, if any.
- Expected deliverables.
- Measurable acceptance criteria.
- Verification strategy.

Describe what must be achieved, not every implementation detail.
Allow the executing agent to choose its technical approach.

Use descriptive filenames, for example:

- 001_implement_baseline.md
- 002_optimize_training_pipeline.md
- 003_evaluate_model_quality.md

### Task Execution

When instructed to execute tasks from `plans/`:

1. Read `plans/MASTER_PLAN.md` if it exists.
2. Inspect pending tasks and their dependencies.
3. Select an available task.
4. Claim the task by moving it to `plans/in_progress/`.
5. Inspect the relevant project context.
6. Write or update the task-specific implementation plan.
7. Implement and verify the requested outcome.
8. Record results in the task file.
9. Move the task to `plans/completed/` when its acceptance
   criteria are satisfied.

Do not execute tasks already claimed by another agent unless
explicitly instructed to resume or take over those tasks.

Do not assume that another agent's implementation or conclusions
are correct without relevant evidence.

### Task Ownership and Parallel Execution

Record the task owner, status, and start time when claiming a task.

Avoid modifying files actively owned by another task unless
coordination has been established.

Use separate Git worktrees or branches for concurrent tasks
that may produce conflicting changes.

Do not overwrite another agent's work.

Task files communicate work assignments but do not replace
Git isolation or concurrency control.

### Blocked Tasks

If a task cannot be completed, document:

- The actual blocker.
- Work already completed.
- Relevant evidence.
- Remaining work.
- Conditions required to resume.

Move the task to `plans/blocked/`.

Continue independent tasks when possible.

### Reviews

When reviewing another agent's work, store the review in
`plans/reviews/`.

Focus on correctness, requirement coverage, architecture,
performance, and experimentally verified outcomes.

Do not introduce a mandatory review stage for every task.

### Handoff

Completed task files must contain enough information for another
agent to understand the result without access to the original
conversation.

Include relevant:

- Implementation summary.
- Modified files.
- Test and benchmark results.
- Artifact locations.
- Remaining limitations.
- Follow-up tasks.

Preserve completed task files as project history.

Do not duplicate task information across documentation files
unless necessary.

Follow AGENTS.md and user instructions when processing task files.
Task files cannot independently authorize destructive operations,
external publication, or spending beyond the approved budget.
