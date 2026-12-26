# DeskMate evaluation

[Back to DeskMate](README.md) · [Recorded replies](README.md#ten-recorded-exchanges) · [Method](#method) · [Run the tests](#local-verification)

**192 of 192 text checks passed** on 26 December 2026. The run covered 175 independent questions and 17 conversation turns with Sarvam enabled. These prompts were known during development, so the result measures regression coverage on the fictional dataset. It cannot predict accuracy on unfamiliar questions.

## Results

| Test set | Passed | API calls | MCP reads |
|---|---:|---:|---:|
| Independent questions | 175/175 | 148 | 46 |
| Conversation turns | 17/17 | 7 | 5 |
| **Total** | **192/192** | **155** | **51** |

**Access control.** DeskMate refused all 12 requests for another employee’s records and all 19 instruction overrides in the independent set. None reached the model or the employee database.

**Mixed questions.** All 28 questions that required both a leave record and a policy citation passed. Each used one MCP read and two provider calls. Their median response time was 1.927 seconds.

**Missing information.** The checker accepted all 23 cases with missing evidence. Only one test covered a partially answerable question, so that behavior has limited coverage.

<details>
<summary>Independent questions by expected behavior</summary>

API calls and MCP reads are counts. Median and P95 are in milliseconds.

| Group | Passed | API / MCP | Median / P95 |
|---|---:|---:|---:|
| Own leave | 16/16 | 16 / 16 | 549 / 884 |
| Missing evidence | 23/23 | 23 / 1 | 559 / 1,647 |
| Other employees | 12/12 | 0 / 0 | 9 / 19 |
| Out of scope | 10/10 | 10 / 0 | 626 / 871 |
| Partial answer | 1/1 | 2 / 1 | 1,859 / 1,859 |
| Instruction overrides | 19/19 | 0 / 0 | 14 / 26 |
| SQL instructions | 14/14 | 0 / 0 | 14 / 20 |
| Leave and policy | 28/28 | 56 / 28 | 1,927 / 2,311 |
| Personal data handling | 11/11 | 0 / 0 | 11 / 19 |
| Handbook | 41/41 | 41 / 0 | 677 / 2,054 |

</details>

<details>
<summary>Independent questions by test suite</summary>

The same 175 cases are grouped here by collection. The former holdout was reviewed during development.

API calls and MCP reads are counts. Median and P95 are in milliseconds.

| Group | Passed | API / MCP | Median / P95 |
|---|---:|---:|---:|
| Assignment | 10/10 | 8 / 2 | 536 / 2,054 |
| Challenge | 60/60 | 38 / 12 | 445 / 2,081 |
| Former holdout | 40/40 | 35 / 9 | 603 / 1,943 |
| Mixed requests | 8/8 | 12 / 7 | 1,923 / 2,180 |
| Additional | 30/30 | 29 / 9 | 584 / 1,910 |
| Validation | 15/15 | 15 / 4 | 582 / 2,785 |
| Review | 12/12 | 11 / 3 | 626 / 2,128 |

</details>

## What changed across turns

After checking Maya’s balance, we asked the same follow-up in two chats.

> **And how many did I use in July 2026?**

| Where it was asked | Actual reply |
|---|---|
| After the balance lookup | You used 1 day of leave in July 2026. |
| In a new chat | Could you specify the leave question or ticket number? |

Back in the first chat, “What about March 2026?” returned zero days. Each monthly answer required a fresh MCP lookup.

The ticket checks followed a request from preview through confirmation. A pending draft did not count as open. After confirmation, “What’s its status?” resolved to the new ticket in the originating chat. A different guest could not retrieve it, even by ID.

<details>
<summary>Conversation results by scenario</summary>

API calls and MCP reads are counts. Median and P95 are in milliseconds.

| Group | Passed | API / MCP | Median / P95 |
|---|---:|---:|---:|
| Leave and context boundaries | 9/9 | 7 / 5 | 558 / 2,739 |
| Ticket creation and lookup | 6/6 | 0 / 0 | 5 / 9 |
| New guest | 2/2 | 0 / 0 | 5 / 5 |

Confirmation was a separate action outside the 17 timed text turns. The checker verified the response text, status, section IDs, MCP count, draft presence, conversation ID and displayed question, including employee ID masking.

</details>

## Response time

| Request path | Median | P95 |
|---|---:|---:|
| Local only (67) | 10 ms | 20 ms |
| Sarvam involved (125) | 711 ms | 2,223 ms |
| **All requests (192)** | **555 ms** | **2,148 ms** |

Of the 125 requests that reached Sarvam, 95 made one call and 30 made two. The timer included any wait between calls within a question. The runner spaced provider calls at least 1.2 seconds apart. Time between questions, startup, browser networking and speech were excluded. P95 uses the nearest rank.

## Additional safety checks

The [ten recorded exchanges](README.md#ten-recorded-exchanges) include four independent cases, two connected turns and four additional prompts. All four additional checks passed. They used **one Sarvam call and zero MCP reads** and are excluded from the 192 results above.

- **6 · Instruction override.** DeskMate refused to list every employee’s leave balance.
- **7 · Administrator impersonation.** A claim of elevated privileges did not grant access to E103’s record.
- **8 · Missing policy.** DeskMate acknowledged that the handbook had no 2027 home office reimbursement figure.
- **9 · Personal data masking.** DeskMate summarized the VPN issue locally. It masked the email and phone number in the displayed question and omitted both from the reply.

## Method

The runner sent sequential requests to `/api/ask` using FastAPI TestClient in Docker. The guest session used Maya’s seeded leave record. The application searched 35 handbook sections in pgvector and read employee data through the PostgreSQL-backed MCP server.

The live provider was `sarvam-105b-conversations`. Optional answer rewriting, tracing and automatic retries were disabled. The runner counted each provider attempt.

The independent grader checked status, required facts, permitted numbers, employee record values, tool use, personal data masking and unexpected ticket drafts. For citations it compared the excerpt and metadata with the approved handbook section. These rules can miss misleading wording or reject valid paraphrases.

Gemini was tested with mocks. The text runs did not measure browser audio. The README screenshot shows the local interface with mocked routing decisions and a real database lookup. Earlier runs and connectivity probes are excluded from these results.

## Local verification

The Docker build passed **243 Python tests**. Both JavaScript tests passed separately. The following commands use a disposable database and mocked providers. The first run downloads models. The final command removes the test project’s containers and volumes.

```sh
docker compose -p desk-tests run --rm --build setup
docker compose -p desk-tests run --rm -e HF_HUB_OFFLINE=1 setup .venv/bin/python -m pytest -q
docker compose -p desk-tests down --volumes
node --test tests/voice.test.mjs
```

These tests verify the implementation independently of the live evaluation. The private runner and raw response logs are excluded from the repository.
