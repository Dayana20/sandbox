"""The traction report copies traction.sql's output into tables and adds only the model cost."""

from scripts.observability.traction_report import render

RAW = """## Window
since_utc|until_utc_exclusive|team_accounts_excluded
2026-12-02|2026-12-07|1
## S1 proposals and decisions (unit: proposals)
proposals|approved|rejected
4|3|1
## Model usage (unit: tasks and tokens; cost = tokens x price per million)
agent_runs|input_tokens|output_tokens|models|prompt_versions
10|30000|1000|gpt-6-luna|2026-12-02.1
"""


def test_every_section_becomes_a_table_with_the_same_numbers():
    text = render(RAW, 0.10, 0.50)

    assert "## S1 proposals and decisions (unit: proposals)" in text
    assert "| proposals | approved | rejected |" in text
    assert "| 4 | 3 | 1 |" in text


def test_the_cost_is_tokens_times_the_price():
    text = render(RAW, 0.10, 0.50)

    # 30,000 x $0.10 / 1M + 1,000 x $0.50 / 1M = $0.0035, over 10 runs
    assert "**$0.0035** for 10 agent runs ($0.00035 per run)" in text


def test_an_empty_section_shows_its_columns_and_no_invented_rows():
    text = render("## Coming back (unit: people)\npeople|active\n", 0.10, 0.50)

    assert "| people | active |" in text
    assert "(no rows)" in text
    assert "| 0 | 0 |" not in text


def test_no_runs_gives_no_cost_per_run():
    raw = "## Model usage (unit: tasks and tokens)\nagent_runs|input_tokens|output_tokens\n0||\n"

    assert "no agent runs in this window" in render(raw, 0.10, 0.50)
