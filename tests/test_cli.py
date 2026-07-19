"""End-to-end CLI wire test: plan -> approve(--yes) -> execute on SimBackend,
with a scripted LLM standing in for Ollama. Verifies the glue in cli._run."""

import argparse

from autodrone import cli
from autodrone.planner.llm import ScriptedClient

PLAN = (
    '[{"action":"takeoff","params":{"alt_m":5}},'
    '{"action":"move","params":{"direction":"forward","distance_m":5}},'
    '{"action":"land","params":{}}]'
)


async def test_cli_runs_full_mission_on_sim(monkeypatch, capsys):
    monkeypatch.setattr(cli, "OllamaClient", lambda **kw: ScriptedClient([PLAN]))
    args = argparse.Namespace(
        prompt="take off, forward 5, land", backend="sim", model="scripted",
        home_lat=47.397742, home_lon=8.545594, safety_config=None, retries=2, yes=True,
    )
    rc = await cli._run(args)
    assert rc == 0
    out = capsys.readouterr().out
    assert "Plan" in out and "completed" in out.lower()
