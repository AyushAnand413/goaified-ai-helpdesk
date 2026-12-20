# HR and IT Helpdesk

An employee asks, “How much leave do I have left, and how much can I carry over?” The first answer depends on a live employee record. The second comes from a policy document. This project brings both answers into one conversation and shows the evidence for each.

**Status** — Design and setup. The application and its tests are still in development.

## Planned workflow

1. Accept a typed or spoken question and apply the same privacy and scope checks to both.
2. Use LangGraph with Gemini or Ollama to choose the relevant sources.
3. Search policy sections with pgvector and read the demo employee's leave balance through a restricted MCP tool.
4. Show a cited answer, flag missing evidence and offer spoken playback.
5. For IT support requests, let the employee review and confirm a mock ticket before creating it.

![How a leave question uses two sources](docs/architecture.png)

[View the scalable diagram](docs/architecture.svg)

All employee records and policy examples are fictional. Keep credentials in a local `.env` file. The [configuration template](.env.example) contains no credentials.
