import pytest

from tuiflow.storage.config_loader import import_class


def test_rejects_modules_outside_allowed_packages():
    with pytest.raises(ValueError, match="只允許"):
        import_class("os:system")
    with pytest.raises(ValueError, match="只允許"):
        import_class("servicesX.evil:Thing")


def test_allows_project_services():
    cls = import_class("services.mock.echo:MockEcho")
    assert cls.__name__ == "MockEcho"
