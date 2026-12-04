# policies

The governance rules PragMattie PMO runs on, written down so a person can read and review them.
People change these files; agents can't. An agent that needs a change writes the new version to
`ci/proposed/policies/` and a person applies it (see `ci/proposed/README.md`).

`apps/api/app/policy.py` is the only code that reads them. It checks each file strictly: a file
that breaks a rule is refused with a message naming the file and the problem, and nothing is
filled in from code. The routes that need a refused or missing file answer 503 until it is fixed.

| File | What it decides |
| --- | --- |
| `project-rules.md` | The rules every feature follows (R1 to R12) |
| `tiers.yaml` | Forecast tiers and which may be approved without a person |
| `approvers.yaml` | Who approves what |
| `risk.yaml` | Probability and impact scales, limits per objective, priority bands and their owners |
| `risk-library.yaml` | The starter risks offered to a project |
| `gates.yaml` | Each gate's checks, person criteria and who decides it; which gates have an ethics review seat for high-impact AI work, and what makes work high-impact (`ethics_review`, required) |
| `changes.yaml` | Who decides a change request, by its size |
| `reporting.yaml` | The limits that rate a status report, and when a report is flagged |
| `autonomy.yaml` | For each step, whether an agent, an agent after a window, or a person does it; and each agent's switch, purpose and owner |

## Editing the agents in `autonomy.yaml`

The `agents` section lists every agent the code knows, exactly once. The loader refuses a file
that leaves one out or names one the code doesn't know; a new agent is added to the code and this
file together. Each agent has:

- `enabled`: `true`, or `false` to switch it off. Its steps then go to each step's `who`.
- `purpose`: one sentence, 200 characters or fewer, saying what it is for. Shown on the Agents
  page.
- `owner`: the role answerable for it (`sponsor`, `project_manager` or `ethics_reviewer`). A
  read-only role (`auditor`, `admin`) can't own an agent.

The simulated client also has `answer` and `acceptance_answer`, what it answers a proposal and an
offered deliverable.

The simulated ethics reviewer (`ethics_reviewer_agent`) only ever reviews while no one holds the
ethics reviewer role; its `ethics_review` step's `who` is always `ethics_reviewer`, and with no such
user the step goes to the sponsor. Everything it records is labelled "Simulated ethics review".

What an agent may do alone is set per step in the `steps` section, not here. The Agents page shows
both. An admin can also switch an agent off on that page, with a reason, and on again; that switch
only ever turns an agent off, so an agent this file disables stays off whatever the page says.
