"""Natural language -> validated MissionPlan.

  prompts    system prompt + few-shot, built from the live action/pattern registry
  llm        multi-vendor chat client (local Gemma via Ollama by default)
  expand     forward-simulate a plan into absolute waypoints (validation/preview)
  validator  parse LLM JSON -> MissionPlan, validate params + safety gates
  planner    orchestrates: prompt -> LLM -> parse -> validate -> (retry) -> plan
"""
