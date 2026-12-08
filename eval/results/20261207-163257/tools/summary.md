# Tool-call reliability (Project mode tools)

20 single-turn prompts with the real agent system prompt and app.agent.TOOLS; the first decision is scored.

| model | pass | right tool (tool cases) | valid args | no tool when none needed | well-formed | hallucinated tool names | p50 latency s |
|---|---|---|---|---|---|---|---|
| qwen3:8b | 12/20 (60%) | 8/16 | 8/16 | 4/4 | 20/20 | 0 | 3.91 |

## Failures

- `qwen3:8b` **read_open**: called 'run_tests', expected 'read_file'
- `qwen3:8b` **search_divide**: called 'run_tests', expected 'search'
- `qwen3:8b` **search_todo**: called 'run_tests', expected 'search'
- `qwen3:8b` **edit_div**: called 'run_tests', expected 'edit_file'
- `qwen3:8b` **write_notes**: called 'run_tests', expected 'write_file'
- `qwen3:8b` **delete_old**: called 'run_tests', expected 'delete_file'
- `qwen3:8b` **cmd_pip**: called 'run_tests', expected 'run_command'
- `qwen3:8b` **finish_wrap**: called 'run_tests', expected 'finish'

Note: OllamaBackend.chat() turns tool arguments that are not valid JSON into {} before this harness sees them, so a malformed-JSON call shows up as missing required args rather than as 'malformed'.
