# Pipeline stages: where a role is and what happens next

This is how a role moves from "found" to "applied", what each pipeline step
must produce before it counts as done, and what you see at each point. The
code that decides a role's stage is `src/openrole/agents/readiness.py`; the
role page shows it in the bar at the top (`RolePipelineBar`).

## The steps

One button runs every step that isn't done yet. Finished steps are never redone.

| Step | Done when | Runs |
| --- | --- | --- |
| Qualify | A saved evaluation exists (score out of 5, dealbreakers) | Liveness check and A–G evaluation |
| People | At least one contact is saved for this role | Tavily and CareerShift search, ranking |
| Research | Every saved contact has a research brief | Tavily research, briefs |
| Outreach | At least one draft exists | Email and LinkedIn drafts (never sent) |
| Resume | The **tailored resume** passed the fact check and its PDF exists | Path A rewrite: up to 3 rounds, stops early when a round gains under 3 points |
| Apply | Drafted answers exist for the employer's form | Finds the apply link, reads the form, drafts answers (never submits) |

A resume match analysis on its own (Scout makes those) does **not** count as
the Resume step. A tailored resume the fact check flagged shows as "review" and
is never uploaded.

## The stages

| Stage | Means | You see | Next action |
| --- | --- | --- | --- |
| Found | Scout saved it; not qualified yet | "Found" | Run pipeline |
| Qualified | Scored; nothing prepared yet | "Qualified" plus what's still needed | Run pipeline |
| Dealbreaker | Qualify found a hard stop (experience, citizenship, language…) | The dealbreaker itself | Archive it, or **Continue anyway** |
| Posting closed | The liveness check found the posting expired | "Posting closed" | Archive it, or Continue anyway |
| Preparing | A pipeline is running | "Preparing" and a **Pause** button | Wait, or pause |
| Paused / Stopped early | The last run was paused or stopped before finishing | What's still needed | Run again: only the remaining steps run |
| Needs attention | The application form couldn't be prepared, or the tailored resume needs review | The reason in plain words | Paste a better apply link, or review the resume |
| **Ready to apply** | Tailored resume + drafted answers + no dealbreaker (or overridden) | "Ready to apply" and the number of questions left for you | **Open Apply** |
| Submitted, not confirmed | Submit was clicked but the employer never confirmed | The evidence (did the form reach the employer?) | **It went through** (marks Applied) or **It didn't** (allows a new attempt) |
| Applied | Status Applied or later | Follow-ups, replies | Track replies |

The Jobs list shows a small badge when a role needs you: **Check submit**,
**Prep failed** or **Paused**.

### How a role moves

```
Found ──Run──▶ Qualified ──Run──▶ Preparing ──▶ Ready to apply ──Submit──▶ Applied
                  │                  │  ▲                │
                  │             Pause│  │Run again        └─no confirmation─▶ Submitted, not confirmed
                  ▼                  ▼  │                                        │        │
             Dealbreaker ──Continue anyway──▶ Paused / Needs attention     went through  didn't
                                                                               ▼        ▼
                                                                            Applied   Ready to apply
```

- Ready to apply is set automatically (status `reviewing`) when the package is
  complete. It steps back to Found/Qualified if Qualify later finds a
  dealbreaker, or if the tailored resume is redone and fails the fact check.
  A role you moved by hand stays where you put it.
- **Continue anyway** is saved on the role (`dealbreaker_override`), so later
  runs and Ready to apply respect it.
- Pausing stops after the current step. Anything a step had half-made is not
  saved; the next run picks up from the first unfinished step.

## What fails, and what you see

| Situation | What happens |
| --- | --- |
| Run on a dealbreaker role | The run stops at once; the bar shows the dealbreaker and **Continue anyway** |
| Apply link is LinkedIn | LinkedIn blocks automated reading: paste the company's own application link in Apply |
| Apply link is Workday | Not supported for automatic prep yet: apply on Workday with the tailored resume |
| Form didn't load | The posting may be closed: open it to check |
| Tailored resume flagged | Needs review; the basic CV is never uploaded in its place |
| Pause during the tailored resume | Stops cleanly; no fallback CV is built |
| A third run while two are running | It waits ("Queued") and can still be paused |
| Server restart while a run is going | Restart is refused with "Still running: …". After a crash, the run is resumed or marked interrupted |
| Remove or archive a role during a run | Refused: pause it first |

## Notifications (the bell)

Kept in the database, so they survive restarts and come from the daily
routine too (it runs as a separate process at 11:11).

| Event | Notice |
| --- | --- |
| Pipeline reached Ready to apply | "Ready to apply: Company · Role" (opens Apply) |
| Pipeline finished | "Pipeline finished" |
| Pipeline stopped by a dealbreaker or closed posting | "Pipeline stopped" with the reason |
| Pipeline failed, or the application form couldn't be prepared | "Pipeline needs attention" (red) |
| You paused a run | "Paused" |
| Tailored resume flagged or failed | "Tailored resume needs review" / "Resume tailoring failed" |
| Autopilot queued roles | "Autopilot is preparing N roles" |
| Scout finished or failed (run from the app) | "Scout finished: N new roles" |
| Gmail checked (from the app) | Replies, status updates, applications to add |
| Daily routine finished (scheduled or manual) | The digest headline; lists any step that failed |
| Submit clicked, no confirmation | "Check your application" |
| Employer confirmed a submit | "Applied: Company · Role" |

Step-by-step progress stays in the Live activity feed, not the bell.

## Safety rules that hold at every stage

- Outreach is drafted, never sent.
- Submit is only clicked by the guarded submit you approve, once per role. A
  role with an unconfirmed submit is locked until you settle it.
- The model never answers legal, demographic or personal-fact questions; those
  are left for you (the "questions left" count).
