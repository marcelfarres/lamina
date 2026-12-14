# 4. An assistant works in a paired tab, and the person wins

Date: 2026-12-13

## Context

Lamina gets an MCP server, so that an AI assistant can work on a project with the person at the page. The assistant
must continue the person's work: the same model, settings and selection, and what the person changed last.

The page owns the settings. It sends all of them with each slice, with the tab's client id. The server keeps the last
slice as the tab's session, and the page reads that session only when it loads. A newer slice of a client stops the
older one.

Two designs were possible:

- The assistant uses its own client id. It then works on a second project beside the page, and nothing is continued.
- The assistant uses the tab's session. Without more, the page never sees the assistant's change, and the person's
  next slice sends the old settings and erases it.

## Decision

The assistant works in one tab, paired by a token (owner, 2026-12-13). The page's "Connect an assistant" makes the
token and shows the command to paste into the assistant. The server keeps the token → client map outside the folder
it serves at `/jobs/`. "Disconnect" deletes the token.

- The session has a revision number and says who made it (`page` or `assistant`). The server keeps the settings of
  the last revisions.
- Each slice says which revision its settings are based on. When that revision is old, the sender's own changes go on
  top of the current settings. So a change of the assistant is not erased by a page form that is a few seconds old.
- The person wins a race. An assistant slice does not start while a page slice runs. A page slice stops an assistant
  slice, and the assistant is told what the person changed.
- An assistant change goes into the page at once, as one undo step, with a line that says what changed and why. The
  page applies only the changed settings. It fetches the answer that the server kept, and does not slice again.
- Each answer to the assistant starts with what the person changed since the assistant's last call.

## Consequences

- The page polls the session while an assistant is paired.
- Library actions, model swaps and the assistant's points need the tab open: the server queues them, and the page
  runs them with its own code. Reading the state and slicing do not need the tab.
- Disconnect stops the tools. It does not stop download links that the assistant already has: they carry the client
  id, as the page's links do.
- MCP is on for a local install. Docker needs `LAMINA_MCP=1`. Public addresses, such as the Hugging Face Space, never
  have it. `/mcp` answers only on the server's own names (ADR 0003) and only with a token.
