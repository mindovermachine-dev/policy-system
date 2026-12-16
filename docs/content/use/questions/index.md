---
title: Ask a question
description: Get an answer from the compliance graph, with a source for each claim.
---

1. Ask Claude your question, for example:

   ```text
   What obligations does the Cyber Resilience Act place on manufacturers,
   and which of our policies cover them?
   ```

2. Read how Claude understands the question and its scope. If it is wrong, correct it. Claude reads nothing from the graph
   until you confirm.
3. Read the answer. Each claim has a source reference. The last line confirms that the graph was queried live, and says
   whether the answer held up when Claude tried to disprove it.
4. To see the work behind the answer, ask for the query, the retrieved data or the details of the verification.

If the graph cannot answer, Claude says so and does not fill the gap from its own knowledge. A new server has an empty graph, so
[load a regulation](../regulations/) first.

If a query fails just after you start Claude, try again. The connection can need a moment.

The skill is `ps-qna`. Every signed-in user can ask questions.
