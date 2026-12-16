---
title: "CUC-11: Return and resume"
description: How a user of ps-client finds earlier work again, in its current state.
---

| | |
| --- | --- |
| Actor | Any logged-in user who returns to earlier work, on the same device or another |
| Goal | The user is back in the earlier conversation, with its artifacts in their current state, the scores kept and a true recap |

The other use cases refer to this page for what happens when a user leaves and comes back.

## Entry points

All of these restore the same conversation with its artifacts. None of them makes a second copy.

- The list of conversations in the Library, also those that belong to no document.
- The list of documents in the Library, which opens the one conversation of that document.
- An Inbox item ([CUC-12](../act-on-assignment/)), which opens the conversation and the artifact it is about.
- A notification that a run has finished ([CUC-04](../ingest-regulation/)), which opens the conversation that watched it.

## Preconditions

- The conversation or document is on the server, and the user is logged in and may see it. Weeks may have passed.

## Beats

1. **Choose a way in.** The result is the same for each.
2. **Restore the current state.** The tabs show what is true now, not what the user last saw. A draft has its current content and scores, also after edits from another session. A run has its current stage or its record. A proposed document is read-only. An approval is pending or expired. What cannot be fetched is grey, never shown as current.
3. **Recap.** The chat says where things stood and what has changed: a section that passed, a run that finished, an approval that expired. It takes this from the conversation and the artifacts.
4. **Continue.** A document has one conversation, which is part of its governance record, and every way in continues it. A conversation without a document continues in the same way.
5. **Pick up unfinished work.** Writing continues at the section where it stopped ([CUC-09](../author-policy-tree/)). An approval can be checked, and if it expired, the user starts again from the preview (CUC-06, CUC-07). The record of a finished run is there (CUC-04, CUC-05).

## Artifacts

Those of the conversation. This use case adds none.

## Approvals and notifications

None. Returning never starts a ceremony again. The client reports an expired approval and does not renew it silently.

## Contracts touched

- **H-5 Session persistence:** the client half. This use case defines it.
- **PSC-6 Conversation persistence:** the server half.
- **PSC-1 Document read** and **PSC-4 Scoring:** the full content and the stored scorecards. The scores are kept only because they are stored, not made again.
- **PSC-5 Document sync:** the current state on opening, and updates after that.
- **PSC-8 Run progress:** the state of a run after its conversation was closed.
- **H-3 Context management:** the context of the model is rebuilt from a conversation that may be weeks long.
- **NFR-1:** the same on desktop and web.

## Open points

- **A draft that a colleague opens** is [Q-10](../../#open-questions). Because a document has only one conversation, the answer matters.
- **Freezing and keeping conversations** is Q-11. The invitation link in a conversation ([CUC-02](../invite-user/)) is the first case that speaks for removing parts of one.
- **A recap of a long conversation.** The model can get the full text, a summary from the server or a shortened version. That belongs to TD-1. The recap must never contradict the artifacts.
- **The Library with hundreds of conversations.** Order, search and whether runs are listed are not designed, and the lists will not be usable without them.
