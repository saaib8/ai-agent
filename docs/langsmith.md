# LangSmith tracing

LangSmith shows how each chat turn ran, as a tree of steps in a web app. The
code is `app/observability/tracing.py`; its tests are `tests/unit/test_tracing.py`.

## Where to look

Traces are not in the service's logs. They are sent to LangSmith and read in a
browser:

1. Open https://smith.langchain.com (or https://eu.smith.langchain.com for an
   EU account) and sign in.
2. Open **Tracing projects** and choose the project. Each environment has its
   own: `zory-agent-local`, `zory-agent-stage`, `zory-agent-prod`
   (`ZORY_LANGSMITH__PROJECT` to choose another).
3. Each row is one turn, named `chat_turn`, with its time, tokens and whether it
   failed. Open one to see its tree:

```text
chat_turn
├─ load_session
├─ run_agents
│   └─ agent_team
│       ├─ supervisor
│       │   └─ ChatOpenAI                 model, tokens, time
│       ├─ sara
│       │   ├─ ChatOpenAI                 the step that chose a tool
│       │   ├─ search_products            zory_status, zory_code
│       │   │   └─ embed                  ranking by meaning: model, tokens
│       │   └─ ChatOpenAI                 the step that replied
│       └─ supervisor
├─ persist_session
└─ build_public_response
```

A model call made outside LangChain - a structured read such as the history
summary or a floor plan, named `parse:<Schema>` - and every `embed` sit under
the step that made them.

To find one chat, filter on metadata: `zory_session_id`, `zory_store_id`, or
`zory_trace_id` - the request id the service logs as `trace_id`, so a log line
and its trace are found from each other.

## What is sent, and what never is

Sent: each step's name, type, start and end, its place in the graphs, the model
and provider, token counts, a tool's outcome (`zory_status`, `zory_code`), an
error's **type**, and the turn's store, session, request id, environment and
prompt version.

Never sent: anything the customer said, any reply, any prompt or instruction,
the session brief, a tool's arguments or results, the tools offered to a model,
an error's message or traceback. The customer's words are personal data, and
CLAUDE.md 22 keeps them out of every log; LangSmith is a log kept by someone
else.

This is fixed in code, not in settings. The client hides every input and output
and passes everything else through an allowlist (`safe_only`, `HidingClient`).
LangSmith's own hiding misses a model's serialized description and its call
settings; `HidingClient` takes those out as well. Tracing is also switched on
or off for the whole process at startup, so a `LANGSMITH_TRACING` variable
cannot send traces through LangSmith's default client, which hides nothing.

`tests/unit/test_tracing.py` runs a real turn through the real client and fails
if any of the conversation, the instructions or the key would be sent. Run it
after upgrading `langsmith`, `langchain-core` or `langgraph`.

## Settings

| Variable | Default | |
|---|---|---|
| `ZORY_LANGSMITH__API_KEY` | none | Tracing is on once this is set. |
| `ZORY_LANGSMITH__ENABLED` | `true` | `false` turns tracing off with the key kept. |
| `ZORY_LANGSMITH__PROJECT` | `zory-agent-<environment>` | |
| `ZORY_LANGSMITH__ENDPOINT` | `https://api.smith.langchain.com` | EU: `https://eu.api.smith.langchain.com` |
| `ZORY_LANGSMITH__SAMPLING_RATE` | `1.0` | The share of turns traced. |
| `ZORY_LANGSMITH__FLUSH_TIMEOUT_S` | `5` | How long shutdown waits for unsent traces. |

Locally the key goes in `.env`. On stage and prod it goes in the AWS secret, as
`{"langsmith": {"api_key": "..."}}`. Leave it out of prod's secret to keep prod
untraced.

## What it does not show yet

- Steps that do not run a tool: a call refused for its arguments, a reply and a
  hand-back show only as the model step before them. The service's own
  `agent_turn_completed` log line still lists every one.
- Image generation and speech-to-text calls are not traced.
