from devtest import config


def test_local_file_and_environment_override_the_defaults(tmp_path):
    base, local = tmp_path / "devtest.toml", tmp_path / "devtest.local.toml"
    base.write_text('gateway = ""\nmin_free_mb = 60\nping_count = 20\n')
    local.write_text('gateway = "192.0.2.1"\nmin_free_mb = 40\n')
    settings = config.load((base, local), {"DEVTEST_MIN_FREE_MB": "30"})
    assert settings == {"gateway": "192.0.2.1", "min_free_mb": 30, "ping_count": 20}


def test_a_missing_local_file_is_fine(tmp_path):
    base = tmp_path / "devtest.toml"
    base.write_text("min_free_mb = 60\n")
    assert config.load((base, tmp_path / "absent.toml"), {}) == {"min_free_mb": 60}
