"""Tests for the deploy-time branded-app registry and door gating (ADR-074)."""

import pytest

from shared.app_registry import (
    ALL_UPLOAD_METHODS,
    DEFAULT_APP_SLUG,
    DEFAULT_SURFACE,
    SURFACE_ELECTRON,
    SURFACE_WEB,
    UPLOAD_FOLDER,
    UPLOAD_GENERATE,
    UPLOAD_LIVE_FOLDER,
    UPLOAD_LIVE_URL,
    UPLOAD_MIRROR,
    UPLOAD_SHEET,
    UPLOAD_TENANT_PUSH,
    allowed_upload_methods,
    get_active_app,
    get_active_surface,
    get_app,
    is_upload_method_allowed,
    list_apps,
)


# --- registry -----------------------------------------------------------


def test_registry_has_the_three_apps():
    assert {a.slug for a in list_apps()} == {"platform", "mirror", "filescape"}


def test_specs_carry_complete_branding():
    for app in list_apps():
        assert app.display_name and app.tagline
        assert app.default_theme in ("light", "dark")
        # every declared method is a known token
        for surface, methods in app.upload_methods.items():
            assert surface in (SURFACE_WEB, SURFACE_ELECTRON)
            assert set(methods) <= set(ALL_UPLOAD_METHODS)


def test_platform_default_theme_is_dark_so_the_flag_is_a_no_op_today():
    # The client's pre-brand default was dark; platform must not change it.
    assert get_app("platform").default_theme == "dark"


# --- active app / surface resolution ------------------------------------


def test_defaults_when_unset(monkeypatch):
    monkeypatch.delenv("LATENTLAB_APP", raising=False)
    monkeypatch.delenv("LATENTLAB_SURFACE", raising=False)
    assert get_active_app().slug == DEFAULT_APP_SLUG == "platform"
    assert get_active_surface() == DEFAULT_SURFACE == "web"


@pytest.mark.parametrize("slug", ["platform", "mirror", "filescape"])
def test_app_reads_env(monkeypatch, slug):
    monkeypatch.setenv("LATENTLAB_APP", slug)
    assert get_active_app().slug == slug


def test_app_env_is_case_insensitive_and_trimmed(monkeypatch):
    monkeypatch.setenv("LATENTLAB_APP", "  FileScape ")
    assert get_active_app().slug == "filescape"


def test_unknown_app_falls_back_to_platform(monkeypatch):
    monkeypatch.setenv("LATENTLAB_APP", "nope")
    assert get_active_app().slug == "platform"


def test_unknown_surface_falls_back_to_web(monkeypatch):
    monkeypatch.setenv("LATENTLAB_SURFACE", "ios")
    assert get_active_surface() == "web"


# --- per-(app, surface) allowlists --------------------------------------


def test_platform_web_opens_every_door_but_the_social_media_and_mail_ones():
    """Mirror's door belongs to Mirror; the Apple Mail door (ADR-082) reads
    the Mac user's own mail store and exists only in the filescape app."""
    methods = set(allowed_upload_methods(get_app("platform"), SURFACE_WEB))
    assert methods == set(ALL_UPLOAD_METHODS) - {UPLOAD_MIRROR, "mail"}
    assert "mail" not in allowed_upload_methods(get_app("platform"), SURFACE_ELECTRON)
    assert "mail" not in allowed_upload_methods(get_app("mirror"), SURFACE_WEB)


def test_platform_electron_closes_generate_tenant_push_and_the_social_media_door():
    methods = set(allowed_upload_methods(get_app("platform"), SURFACE_ELECTRON))
    assert UPLOAD_GENERATE not in methods
    assert UPLOAD_TENANT_PUSH not in methods
    assert UPLOAD_MIRROR not in methods
    assert {UPLOAD_SHEET, UPLOAD_FOLDER, UPLOAD_LIVE_URL, UPLOAD_LIVE_FOLDER} == methods


def test_the_social_media_door_is_the_mirror_products_alone():
    # Latent Lab never shows the Algorithmic Mirror tab; that door opens
    # only on the Mirror deployment.
    for surface in (SURFACE_WEB, SURFACE_ELECTRON):
        assert UPLOAD_MIRROR not in allowed_upload_methods(get_app("platform"), surface)
        assert UPLOAD_MIRROR in allowed_upload_methods(get_app("mirror"), surface)


def test_mirror_allows_only_the_social_media_door():
    for surface in (SURFACE_WEB, SURFACE_ELECTRON):
        assert allowed_upload_methods(get_app("mirror"), surface) == (UPLOAD_MIRROR,)


def test_filescape_web_exposes_no_door_at_all():
    assert allowed_upload_methods(get_app("filescape"), SURFACE_WEB) == ()


def test_filescape_electron_allows_local_folders_and_apple_mail_only():
    assert set(allowed_upload_methods(get_app("filescape"), SURFACE_ELECTRON)) == {
        UPLOAD_FOLDER,
        UPLOAD_LIVE_FOLDER,
        "mail",
    }


def test_is_upload_method_allowed_uses_active_pair(monkeypatch):
    monkeypatch.setenv("LATENTLAB_APP", "filescape")
    monkeypatch.setenv("LATENTLAB_SURFACE", "web")
    assert not is_upload_method_allowed(UPLOAD_FOLDER)
    monkeypatch.setenv("LATENTLAB_SURFACE", "electron")
    assert is_upload_method_allowed(UPLOAD_FOLDER)
    assert not is_upload_method_allowed(UPLOAD_SHEET)


# --- HTTP gate (route dependency) ---------------------------------------


def test_route_dependency_raises_404_for_a_closed_door(monkeypatch):
    fastapi = pytest.importorskip("fastapi")
    import sys, pathlib

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app_server"))
    from app_gating import require_upload_method

    monkeypatch.setenv("LATENTLAB_APP", "mirror")
    monkeypatch.setenv("LATENTLAB_SURFACE", "web")

    # open door: returns silently
    require_upload_method(UPLOAD_MIRROR)()

    # closed door: 404 naming the deployment and the method
    with pytest.raises(fastapi.HTTPException) as exc:
        require_upload_method(UPLOAD_SHEET)()
    assert exc.value.status_code == 404
    assert "Algorithmic Mirror" in exc.value.detail
    assert "'sheet'" in exc.value.detail


def test_live_source_door_routes_folder_to_live_folder_and_the_rest_to_live_url():
    pytest.importorskip("fastapi")
    import sys, pathlib

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app_server"))
    from app_gating import live_source_upload_method

    assert live_source_upload_method("folder") == UPLOAD_LIVE_FOLDER
    assert live_source_upload_method(" Folder ") == UPLOAD_LIVE_FOLDER
    for other in ("git", "gdrive", "push", "", None):
        assert live_source_upload_method(other) == UPLOAD_LIVE_URL


def test_filescape_electron_can_open_a_local_folder_source_but_not_a_git_one(monkeypatch):
    pytest.importorskip("fastapi")
    import sys, pathlib

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app_server"))
    from app_gating import live_source_upload_method, require_upload_method

    monkeypatch.setenv("LATENTLAB_APP", "filescape")
    monkeypatch.setenv("LATENTLAB_SURFACE", "electron")
    require_upload_method(live_source_upload_method("folder"))()  # open
    with pytest.raises(Exception):
        require_upload_method(live_source_upload_method("git"))()  # closed


def test_route_dependency_names_are_distinct_per_method():
    pytest.importorskip("fastapi")
    import sys, pathlib

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app_server"))
    from app_gating import require_upload_method

    names = {require_upload_method(m).__name__ for m in ALL_UPLOAD_METHODS}
    assert len(names) == len(ALL_UPLOAD_METHODS)
