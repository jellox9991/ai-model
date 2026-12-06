# Tool-call reliability (Project mode tools)

20 single-turn prompts with the real agent system prompt and app.agent.TOOLS; the first decision is scored.

| model | pass | right tool (tool cases) | valid args | no tool when none needed | well-formed | hallucinated tool names | p50 latency s |
|---|---|---|---|---|---|---|---|
| mock | 1/20 (5%) | 2/16 | 1/16 | 0/4 | 20/20 | 0 | 0.1 |

## Failures

- `mock` **read_open**: called 'set_step', expected 'read_file'
- `mock` **read_show**: called 'set_step', expected 'read_file'
- `mock` **list_all**: called 'set_step', expected 'list_files'
- `mock` **list_tests**: called 'set_step', expected 'list_files'
- `mock` **search_divide**: called 'set_step', expected 'search'
- `mock` **search_todo**: called 'set_step', expected 'search'
- `mock` **tests_run**: called 'set_step', expected 'run_tests'
- `mock` **tests_check**: called 'set_step', expected 'run_tests'
- `mock` **edit_div**: called 'set_step', expected 'edit_file'
- `mock` **write_notes**: called 'set_step', expected 'write_file'
- `mock` **delete_old**: called 'set_step', expected 'delete_file'
- `mock` **cmd_pip**: called 'set_step', expected 'run_command'
- `mock` **cmd_script**: called 'set_step', expected 'run_command'
- `mock` **step_done**: arg 'step'='1' doesn't match 2; arg 'status'='in_progress' doesn't match 'done'
- `mock` **finish_wrap**: called 'set_step', expected 'finish'
- `mock` **none_define**: called ['set_step'] but no tool was expected
- `mock` **none_tuple**: called ['set_step'] but no tool was expected
- `mock` **none_math**: called ['set_step'] but no tool was expected
- `mock` **none_thanks**: called ['set_step'] but no tool was expected

Note: OllamaBackend.chat() turns tool arguments that are not valid JSON into {} before this harness sees them, so a malformed-JSON call shows up as missing required args rather than as 'malformed'.
