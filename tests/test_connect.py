import tomllib

import pytest

from connect import install


def test_install_preserves_config_and_idempotent(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    config = home / ".codex"
    config.mkdir()
    path = config / "config.toml"
    old = b"# this comment and spacing must survive\r\n[mcp_servers.unrelated]\r\ncommand = 'abc'\r\n"
    path.write_bytes(old)
    _, skill = install(home, config)
    assert (skill / "SKILL.md").exists()
    after = path.read_bytes()
    assert after.startswith(old)
    doc = tomllib.loads(after.decode())
    assert set(doc["mcp_servers"]) == {"unrelated", "wechat-desk"}
    install(home, config)
    assert path.read_bytes() == after
    (skill / "SKILL.md").write_text("changed")
    with pytest.raises(RuntimeError):
        install(home, config)
    assert (skill / "SKILL.md").read_text() == "changed"


def test_no_override(tmp_path):
    config = tmp_path / "config.toml"
    old = b"[mcp_servers.wechat-desk]\ncommand='existing'\n"
    config.write_bytes(old)
    with pytest.raises(RuntimeError):
        install(tmp_path, tmp_path)
    assert config.read_bytes() == old
