"""write_env: replace existing or commented-out keys, append missing ones, keep the rest."""

from bakery.setup_cli import nasiko_agents, write_env


def test_write_env_replaces_and_appends(tmp_path):
    env = tmp_path / ".env"
    env.write_text("OPENAI_API_KEY=sk-x\n# DAPR_APP_ID=\nDAPR_API_TOKEN=old\n# other comment\n")
    write_env(env, {"DAPR_APP_ID": "a", "DAPR_API_TOKEN": "t", "DAPR_HTTP_ENDPOINT": "h"})
    assert env.read_text().splitlines() == [
        "OPENAI_API_KEY=sk-x",
        "DAPR_APP_ID=a",
        "DAPR_API_TOKEN=t",
        "# other comment",
        "DAPR_HTTP_ENDPOINT=h",
    ]


PS = """Created by you (2):
 AGENT ID                               NAME                  STATUS    VERSION   URL
 7c66db87-8d33-47d2-bcb5-790af0c4e82d   michelin-brigade       running   0.4.3     https://free.app.nasiko.com/api/agents/7c66db87-8d33-47d2-bcb5-790af0c4e82d/
 69d07313-63ce-4c06-b507-220d578ba2d1   brief-graph-diagrid   parked    1.1.3     https://free.app.nasiko.com/api/agents/69d07313-63ce-4c06-b507-220d578ba2d1/
"""


def test_nasiko_agents_parses_ps():
    assert nasiko_agents(PS) == [
        ("7c66db87-8d33-47d2-bcb5-790af0c4e82d", "michelin-brigade"),
        ("69d07313-63ce-4c06-b507-220d578ba2d1", "brief-graph-diagrid"),
    ]
