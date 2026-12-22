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

- The page asks for news every 2 seconds while an assistant is paired. Behind another tab, a browser lets it ask only
  about once a minute. The page then asks at once when the person comes back to it.
- The page says which revision its settings are based on only while an assistant is paired. Two copies of a tab without
  an assistant work as before.
- The library, the materials and the machines are lists of the page, and some are only in that browser. So `library`
  and `set_up` need the tab open: the server leaves the request, one tab takes it, runs it with the page's own code and
  answers. When no tab takes it in 90 seconds, the request is taken back and the assistant is told that nothing was
  done. All other tools work without the tab.
- The assistant saves only new versions. It never writes onto a version and never deletes one.
- Disconnect stops the tools, and the download links that the assistant already has. A link holds a seal made from the
  pairing's token, not the client id: who has the client id can open the tab itself.
- A slice writes its plan, which every download is made from, only when nothing can refuse it any more. So the cut
  files are always those of the project in the page.
- MCP is on for a local install. Docker needs `LAMINA_MCP=1`. Public addresses, such as the Hugging Face Space, never
  have it. `/mcp` answers only on the server's own names (ADR 0003) and only with a token.
