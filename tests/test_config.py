import importlib
import os


def reload_config(env: dict):
    for k, v in env.items():
        os.environ[k] = v
    import core.config as config_module

    importlib.reload(config_module)
    return config_module.CONFIG


def test_defaults(monkeypatch):
    for var in ["ENABLE_PREFETCH", "SLEEP_MINUTES", "DELAY_MINUTES", "DRY_RUN"]:
        monkeypatch.delenv(var, raising=False)
    cfg = reload_config({})
    assert cfg.SLEEP_MINUTES == 30
    assert cfg.DELAY_MINUTES == 120
    assert cfg.DRY_RUN is True
    assert cfg.ENABLE_PREFETCH is False
    assert cfg.ENABLE_SONARR is True
    assert cfg.ENABLE_RADARR is True
    assert cfg.PREFERRED_RELEASE == "either"
    assert cfg.MEDIA_SERVER_TYPE == "jellyfin"
    assert cfg.PREFETCH_NUM == 2
    assert cfg.PREFETCH_REQUEST_SEASONS is True


def test_env_overrides(monkeypatch):
    cfg = reload_config(
        {
            "ENABLE_PREFETCH": "1",
            "DRY_RUN": "0",
            "MEDIA_SERVER_USERS": "John, 12345 , Axel F",
            "MEDIA_SERVER_TYPE": "Plex",
        }
    )
    assert cfg.ENABLE_PREFETCH is True
    assert cfg.DRY_RUN is False
    assert cfg.MEDIA_SERVER_USERS == ["John", "12345", "Axel F"]
    assert cfg.MEDIA_SERVER_TYPE == "plex"


def test_sonarr_instances_primary_only(monkeypatch):
    monkeypatch.delenv("SONARR_INSTANCES", raising=False)
    cfg = reload_config({"SONARR_URL": "http://a:1/", "SONARR_API_KEY": "k", "SONARR_API_VERSION": "auto"})
    insts = cfg.sonarr_instances()
    assert [(i.name, i.url, i.api_key) for i in insts] == [("sonarr", "http://a:1", "k")]


def test_sonarr_instances_extra_json(monkeypatch):
    cfg = reload_config(
        {
            "SONARR_URL": "http://a:1",
            "SONARR_API_KEY": "k",
            "SONARR_NAME": "main",
            "SONARR_INSTANCES": '[{"name":"kids","url":"http://b:2/","api_key":"k2","libraries":["Kids TV"]}]',
        }
    )
    insts = cfg.sonarr_instances()
    assert [i.name for i in insts] == ["main", "kids"]
    assert insts[1].url == "http://b:2" and insts[1].libraries == ("Kids TV",)


def test_sonarr_instances_without_primary(monkeypatch):
    monkeypatch.delenv("SONARR_URL", raising=False)
    monkeypatch.delenv("SONARR_API_KEY", raising=False)
    cfg = reload_config({"SONARR_INSTANCES": '[{"name":"only","url":"http://b","api_key":"k"}]'})
    assert [i.name for i in cfg.sonarr_instances()] == ["only"]


def test_sonarr_instances_rejects_bad_config(monkeypatch):
    import pytest

    cfg = reload_config({"SONARR_URL": "http://a", "SONARR_API_KEY": "k", "SONARR_NAME": "x", "SONARR_INSTANCES": "not json"})
    with pytest.raises(ValueError, match="not valid JSON"):
        cfg.sonarr_instances()
    cfg = reload_config({"SONARR_INSTANCES": '[{"name":"a","url":"http://b"}]'})
    with pytest.raises(ValueError, match="name, url and api_key"):
        cfg.sonarr_instances()
    cfg = reload_config({"SONARR_INSTANCES": '[{"name":"x","url":"http://b","api_key":"k"}]'})
    with pytest.raises(ValueError, match="duplicate"):
        cfg.sonarr_instances()
