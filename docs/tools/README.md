# Tools documentation

Guides for the desktop apps and the MCP components in [`tools/`](../../tools/). The SDK documentation itself is in [`docs/`](../README.md).

| Guide | What it covers |
|-------|----------------|
| [AI Assistants](ai-assistants.md) | Set up Claude Code and Claude Desktop to drive instruments: the Hamilton plugin, skills, and approval prompts before real hardware moves |
| [AI Assistant app](ai-assistant-app.md) | Desktop app for running the instrument by chatting with an AI agent: approvals, deck view, status, saved conversations, network spokes and hubs |
| [SDK Studio](sdk-studio.md) | Desktop app for building and running flows from drag-and-drop command cards: variables, loops and conditions, run any part, 3D deck view, saved flows, and Generate Script / Import Script |
| [Script Manager](script-manager.md) | Desktop app for keeping shortcuts to Python scripts and running them: Simulate / Live toggle, pause, live line highlight, prompts and error recovery, consumables, sample tracking and run summary |
| [MCP Guide](mcp-guide.md) | The MCP spoke, hub and orchestrator client: every mode, strengths and limits, and setup for AI agents and orchestration software |
| [MCP error monitoring](mcp-error-monitoring.md) | Being told about instrument errors and operator prompts as they happen: a webhook receiver, an optional long-poll monitor, and the Hub dashboard and API |
| [Log Viewer](log-viewer.md) | Desktop app for reading run logs: errors broken down for root cause, trace, summary, sample tracking, recent VENUS runs |
| [Dialog Designer](dialog-designer.md) | Desktop tool for designing operator dialogs (inputs, dropdowns, file pickers, buttons), exporting them as Python modules and showing them from a script with one call; installed with the SDK |

The apps are installed with `VenusPythonSdkInstaller.exe` in the repository root; each guide names the installer option for its app.
