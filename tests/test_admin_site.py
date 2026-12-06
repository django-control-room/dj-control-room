"""
Tests for admin site support in the admin integration layer.

The hub registers its dashboard and panel entries on the admin site set by
``DJ_CONTROL_ROOM_SETTINGS["ADMIN_SITE"]`` and removes panel placeholder entries
from every site a panel may have registered them on.

The site itself is resolved by ``PanelConfig.get_admin_site()`` in
dj-control-room-base. Most tests stub that resolver, so they pass with base
releases that do not have it yet; the one test that reads the real setting is
skipped on those releases.
"""

from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import MagicMock, patch

from django.contrib import admin
from django.db import models
from django.test import TestCase, override_settings

from dj_control_room.admin_integration import (
    _register_panel_admin,
    get_hub_admin_site,
    unregister_panel_placeholders,
)
from dj_control_room_base.core import PanelConfig


# A second admin site next to Django's default one.
custom_site = admin.AdminSite(name="custom")

_CUSTOM_SITE_PATH = f"{__name__}.custom_site"
_INTEGRATION = "dj_control_room.admin_integration"


def _stub_config(site):
    """A panel config stand-in whose get_admin_site() returns ``site``."""
    return SimpleNamespace(get_admin_site=lambda: site)


def _make_panel(registry_id, config=None):
    """Return a minimal mock panel whose get_config() returns ``config``."""
    panel = MagicMock()
    panel._registry_id = registry_id
    panel.app_name = registry_id
    panel.name = f"Panel {registry_id}"
    panel.get_url_name.return_value = "index"
    panel.get_config.return_value = config
    return panel


def _make_placeholder_model(panel_id):
    """An unmanaged model labelled with the panel id, like a panel's placeholder."""
    meta = type("Meta", (), {"managed": False, "app_label": panel_id})
    name = f"{panel_id.title().replace('_', '')}Placeholder"
    return type(name, (models.Model,), {"__module__": __name__, "Meta": meta})


def _unregister_if_registered(site, model):
    if model in site._registry:
        site.unregister(model)


class TestGetHubAdminSite(TestCase):
    def test_falls_back_to_default_site_without_a_resolver(self):
        """An older base has no get_admin_site(); the default site is used."""
        with patch(f"{_INTEGRATION}.hub_panel_config", SimpleNamespace()):
            self.assertIs(get_hub_admin_site(), admin.site)

    def test_uses_the_site_resolved_by_the_hub_config(self):
        with patch(f"{_INTEGRATION}.hub_panel_config", _stub_config(custom_site)):
            self.assertIs(get_hub_admin_site(), custom_site)

    @skipUnless(
        hasattr(PanelConfig, "get_admin_site"),
        "needs a dj-control-room-base release with ADMIN_SITE support",
    )
    @override_settings(DJ_CONTROL_ROOM_SETTINGS={"ADMIN_SITE": _CUSTOM_SITE_PATH})
    def test_reads_admin_site_from_the_hub_settings(self):
        self.assertIs(get_hub_admin_site(), custom_site)


class TestRegisterPanelAdminSite(TestCase):
    def _register(self, panel, hub_site=None):
        hub_config = (
            _stub_config(hub_site) if hub_site is not None else SimpleNamespace()
        )
        with patch(f"{_INTEGRATION}.hub_panel_config", hub_config):
            _register_panel_admin(panel)

    def test_entry_is_registered_on_the_hubs_configured_site(self):
        panel = _make_panel("dj_site_test_panel_f")
        default_before = set(admin.site._registry)
        custom_before = set(custom_site._registry)

        self._register(panel, hub_site=custom_site)

        added = set(custom_site._registry) - custom_before
        self.addCleanup(lambda: [custom_site.unregister(m) for m in added])
        self.assertEqual(len(added), 1)
        self.assertEqual(set(admin.site._registry), default_before)

    def test_entry_is_registered_on_the_default_site_without_site_support(self):
        panel = _make_panel("dj_site_test_panel_g")
        before = set(admin.site._registry)

        self._register(panel)

        added = set(admin.site._registry) - before
        self.addCleanup(lambda: [admin.site.unregister(m) for m in added])
        self.assertEqual(len(added), 1)

    def test_registering_the_same_panel_twice_is_a_no_op(self):
        panel = _make_panel("dj_site_test_panel_h")
        before = set(custom_site._registry)
        self._register(panel, hub_site=custom_site)
        added = set(custom_site._registry) - before
        self.addCleanup(lambda: [custom_site.unregister(m) for m in added])

        self._register(panel, hub_site=custom_site)

        self.assertEqual(set(custom_site._registry) - before, added)


class TestUnregisterPanelPlaceholders(TestCase):
    def _run(self, panel, hub_site=None, opted_in=False):
        """Run unregister_panel_placeholders() against a stubbed panel registry."""
        fake_registry = MagicMock()
        fake_registry.get_panels.return_value = [panel]
        fake_registry.is_registered.side_effect = (
            lambda panel_id: panel_id == panel._registry_id
        )
        hub_config = (
            _stub_config(hub_site) if hub_site is not None else SimpleNamespace()
        )
        with patch(f"{_INTEGRATION}.registry", fake_registry), patch(
            f"{_INTEGRATION}.hub_panel_config", hub_config
        ), patch(f"{_INTEGRATION}.should_register_panel_admin", return_value=opted_in):
            unregister_panel_placeholders()

    def _register_placeholder(self, site, panel_id):
        model = _make_placeholder_model(panel_id)
        site.register(model)
        self.addCleanup(_unregister_if_registered, site, model)
        return model

    def test_placeholder_is_unregistered_from_the_panels_configured_site(self):
        panel_id = "dj_site_test_panel_a"
        model = self._register_placeholder(custom_site, panel_id)

        self._run(_make_panel(panel_id, config=_stub_config(custom_site)))

        self.assertNotIn(model, custom_site._registry)

    def test_placeholder_is_unregistered_from_the_hubs_site(self):
        panel_id = "dj_site_test_panel_b"
        model = self._register_placeholder(custom_site, panel_id)

        self._run(_make_panel(panel_id), hub_site=custom_site)

        self.assertNotIn(model, custom_site._registry)

    def test_placeholder_is_still_unregistered_from_the_default_site(self):
        """Panels without site support keep registering on the default site."""
        panel_id = "dj_site_test_panel_c"
        model = self._register_placeholder(admin.site, panel_id)

        self._run(_make_panel(panel_id, config=_stub_config(custom_site)))

        self.assertNotIn(model, admin.site._registry)

    def test_opted_in_panel_keeps_its_placeholder(self):
        panel_id = "dj_site_test_panel_d"
        model = self._register_placeholder(custom_site, panel_id)

        panel = _make_panel(panel_id, config=_stub_config(custom_site))

        self._run(panel, opted_in=True)

        self.assertIn(model, custom_site._registry)

    def test_a_panel_whose_site_cannot_be_resolved_is_skipped(self):
        panel_id = "dj_site_test_panel_e"
        model = self._register_placeholder(admin.site, panel_id)

        def broken():
            raise RuntimeError("broken")

        self._run(_make_panel(panel_id, config=SimpleNamespace(get_admin_site=broken)))

        self.assertNotIn(model, admin.site._registry)

    def test_a_resolver_that_returns_no_admin_site_is_ignored(self):
        panel_id = "dj_site_test_panel_i"
        model = self._register_placeholder(admin.site, panel_id)

        self._run(_make_panel(panel_id, config=_stub_config(MagicMock())))

        self.assertNotIn(model, admin.site._registry)
