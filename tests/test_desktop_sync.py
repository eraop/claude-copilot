import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import claude_copilot_desktop as desktop


class DesktopSyncTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        support = self.home / "Library/Application Support/Claude-3p"
        self.library = support / "configLibrary"
        self.library.mkdir(parents=True)
        self.managed = self.home / "Managed Preferences"
        overrides = patch.object(desktop, "MANAGED_PREFERENCES", self.managed)
        overrides.start()
        self.addCleanup(overrides.stop)
        self.mode = support / "claude_desktop_config.json"
        self.write(self.mode, {"deploymentMode": "3p"})
        profile_id = "5cab8254-8e00-4a9b-b2d7-913d723ee043"
        self.metadata = self.library / "_meta.json"
        self.write(self.metadata, {"appliedId": profile_id, "entries": [{"id": profile_id, "name": "Copilot"}]})
        self.file = self.library / (profile_id + ".json")
        self.original = {
            "inferenceProvider": "gateway", "inferenceCredentialKind": "static",
            "inferenceGatewayBaseUrl": f"http://{desktop.HOST}:{desktop.DESKTOP_PORT}",
            "inferenceGatewayApiKey": "fake-encrypted-key",
            "uiProperty": {"nested": [1, True, None, "本地"]},
        }
        self.write(self.file, self.original)
        self.running = True
        self.ready = True
        self.events = []

    def write(self, path, data):
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def quit(self):
        self.events.append("quit")
        self.running = False

    def reopen(self):
        self.events.append("open")
        self.running = True

    def sync(self, effort, *, quit_desktop=None, reopen=None, **options):
        return desktop.sync_desktop_effort(
            effort, home=self.home, is_running=lambda: self.running,
            quit_desktop=quit_desktop or self.quit, reopen=reopen or self.reopen,
            gateway_ready=lambda: self.ready, **options,
        )

    def test_sync_and_auto_preserve_unrelated_settings(self):
        def quit_with_window_state_change():
            self.quit()
            self.write(self.mode, {"deploymentMode": "3p", "savedWindowState": True})

        before_metadata = self.metadata.read_bytes()
        self.assertTrue(self.sync("xhigh", quit_desktop=quit_with_window_state_change))
        self.assertEqual(self.events, ["quit", "open"])
        self.assertEqual(json.loads(self.file.read_bytes()), dict(
            self.original, defaultModelEffort="xhigh", alwaysStartWithDefaultModel=True,
        ))
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.metadata.read_bytes(), before_metadata)
        self.assertTrue(self.sync(""))
        self.assertEqual(json.loads(self.file.read_bytes()), dict(self.original, alwaysStartWithDefaultModel=True))

    def test_unchanged_opens_code_without_restart_or_write(self):
        self.write(self.file, dict(self.original, defaultModelEffort="low", alwaysStartWithDefaultModel=True))
        identity = self.file.stat().st_ino
        self.assertFalse(self.sync("low"))
        self.assertEqual(self.events, ["open"])
        self.assertEqual(self.file.stat().st_ino, identity)

    def test_automatic_sync_changes_effort_without_opening_closed_desktop(self):
        self.running = False
        self.assertTrue(self.sync("low", open_code=False))
        self.assertEqual(json.loads(self.file.read_bytes())["defaultModelEffort"], "low")
        self.assertFalse(self.sync("low", open_code=False))
        self.assertEqual(self.events, [])
        self.assertFalse(self.running)

    def test_sync_replaces_stale_gateway_key_after_token_change(self):
        self.write(self.file, dict(self.original, defaultModelEffort="low", alwaysStartWithDefaultModel=True))
        self.assertTrue(self.sync("low", key="new-local-key"))
        self.assertEqual(self.events, ["quit", "open"])
        self.assertEqual(json.loads(self.file.read_bytes()), dict(
            self.original, inferenceGatewayApiKey="new-local-key", defaultModelEffort="low",
            alwaysStartWithDefaultModel=True,
        ))
        identity = self.file.stat().st_ino
        self.assertFalse(self.sync("low", key="new-local-key"))
        self.assertEqual(self.file.stat().st_ino, identity)
        self.assertEqual(self.events, ["quit", "open", "open"])
        with self.assertRaises(desktop.DesktopSyncError):
            self.sync("low", key="")
        self.assertEqual(json.loads(self.file.read_bytes())["inferenceGatewayApiKey"], "new-local-key")

    def test_automatic_sync_restarts_running_desktop_only_if_changed(self):
        self.assertTrue(self.sync("medium", open_code=False))
        self.assertEqual(json.loads(self.file.read_bytes())["defaultModelEffort"], "medium")
        self.assertFalse(self.sync("medium", open_code=False))
        self.assertEqual(self.events, ["quit", "open"])
        self.assertTrue(self.running)

    def test_confirmed_restart_refreshes_desktop_without_rewriting_matching_profile(self):
        self.write(self.file, dict(self.original, defaultModelEffort="low", alwaysStartWithDefaultModel=True))
        identity = self.file.stat().st_ino
        for already_running, expected in ((True, ["quit", "open"]), (False, ["open"])):
            with self.subTest(already_running=already_running):
                self.running = already_running
                self.events.clear()
                self.assertFalse(self.sync("low", open_code=False, restart=True))
                self.assertEqual(self.events, expected)
                self.assertEqual(self.file.stat().st_ino, identity)

    def test_confirmed_restart_revalidates_matching_profile_after_quit(self):
        self.write(self.file, dict(self.original, defaultModelEffort="low", alwaysStartWithDefaultModel=True))

        def quit_and_change_profile():
            self.quit()
            self.write(self.file, dict(self.original, defaultModelEffort="high", alwaysStartWithDefaultModel=True))

        with self.assertRaisesRegex(desktop.DesktopSyncError, "changed during sync"):
            self.sync("low", open_code=False, restart=True, quit_desktop=quit_and_change_profile)
        self.assertEqual(self.events, ["quit"])
        self.assertEqual(json.loads(self.file.read_bytes())["defaultModelEffort"], "high")

    def test_reopen_failure_restores_exact_file_and_original_running_state(self):
        before = self.file.read_bytes()

        def reopen_later():
            if self.events == ["quit"]:
                self.events.append("failed")
                raise OSError("Reopen failed")
            self.assertEqual(self.file.read_bytes(), before)
            self.reopen()

        with self.assertRaisesRegex(desktop.DesktopSyncError, "previous configuration was restored"):
            self.sync("high", reopen=reopen_later)
        self.assertEqual(self.events, ["quit", "failed", "open"])
        self.assertEqual(self.file.read_bytes(), before)

    def test_concurrent_change_and_stop_do_not_replace_profile(self):
        concurrently_written = dict(self.original, uiProperty="another writer")

        def concurrent_write():
            self.quit()
            self.write(self.file, concurrently_written)

        with self.assertRaisesRegex(desktop.DesktopSyncError, "changed during sync"):
            self.sync("high", quit_desktop=concurrent_write)
        self.assertEqual(json.loads(self.file.read_bytes()), concurrently_written)
        self.assertEqual(self.events, ["quit"])
        self.running = True

        def stop_while_quitting():
            self.quit()
            self.ready = False

        with self.assertRaisesRegex(desktop.DesktopSyncError, "Start the Claude Copilot gateway"):
            self.sync("high", quit_desktop=stop_while_quitting)
        self.assertEqual(json.loads(self.file.read_bytes()), concurrently_written)

    def test_policy_and_malformed_profile_fail_before_restart(self):
        with self.subTest("device policy"):
            self.managed.mkdir()
            policy = self.managed / desktop.MANAGED_PROFILE
            policy.touch()
            with self.assertRaisesRegex(desktop.DesktopSyncError, "managed"):
                self.sync("high")
            policy.unlink()
        with self.subTest("bootstrap configuration"):
            self.write(self.file, dict(self.original, bootstrapUrl="https://example.com/config"))
            with self.assertRaisesRegex(desktop.DesktopSyncError, "remote server"):
                self.sync("high")
        with self.subTest("symlinked profile"):
            other = self.home / "other.json"
            self.write(other, self.original)
            self.file.unlink()
            self.file.symlink_to(other)
            with self.assertRaisesRegex(desktop.DesktopSyncError, "safely"):
                self.sync("high")
            self.assertEqual(json.loads(other.read_bytes()), self.original)
        self.assertEqual(self.events, [])


    def install(self, effort="high", gateway=True, **options):
        profile = {
            "inferenceProvider": "gateway", "inferenceCredentialKind": "static",
            "inferenceGatewayBaseUrl": f"http://{desktop.HOST}:{desktop.DESKTOP_PORT}",
            "inferenceGatewayAuthScheme": "bearer", "inferenceGatewayApiKey": "new-local-key",
            "alwaysStartWithDefaultModel": True,
        }
        if effort:
            profile["defaultModelEffort"] = effort
        return desktop.install_desktop_profile(
            profile, home=self.home, is_running=lambda: self.running, quit_desktop=self.quit,
            reopen=self.reopen, gateway_ready=(lambda: self.ready) if gateway else None, **options,
        )

    def test_install_without_gateway_only_restarts_running_desktop(self):
        self.ready = False
        self.assertTrue(self.install(gateway=False))
        self.assertEqual(self.events, ["quit", "open"])
        self.assertEqual(json.loads(self.file.read_bytes())["inferenceGatewayApiKey"], "new-local-key")
        self.running = False
        self.assertFalse(self.install(gateway=False))
        self.assertTrue(self.install("low", gateway=False))
        self.assertEqual(self.events, ["quit", "open"])
        self.assertEqual(json.loads(self.file.read_bytes())["defaultModelEffort"], "low")

    def test_install_updates_existing_gateway_profile_in_place(self):
        self.write(self.file, dict(self.original, defaultModelEffort="low", inference={"remote": True}))
        self.assertTrue(self.install(""))
        self.assertEqual(self.events, ["quit", "open"])
        saved = json.loads(self.file.read_bytes())
        self.assertEqual(saved["inferenceGatewayApiKey"], "new-local-key")
        self.assertEqual(saved["uiProperty"], self.original["uiProperty"])
        self.assertNotIn("defaultModelEffort", saved)
        self.assertNotIn("inference", saved)
        self.assertEqual(len(json.loads(self.metadata.read_bytes())["entries"]), 1)
        self.assertEqual(sorted(path.name for path in self.library.iterdir()), sorted([self.file.name, "_meta.json"]))

        identity = self.file.stat().st_ino
        self.assertFalse(self.install(""))
        self.assertEqual(self.file.stat().st_ino, identity)
        self.assertEqual(self.events, ["quit", "open"])

    def test_install_adds_and_applies_new_entry_beside_other_profiles(self):
        other = "604f102c-4462-4455-a4b5-5d5f33299caf"
        self.file.unlink()
        self.write(self.library / f"{other}.json", {})
        self.write(self.metadata, {"appliedId": other, "entries": [{"id": other, "name": "Default"}]})
        self.running = False
        self.assertTrue(self.install())
        self.assertEqual(self.events, ["open"])
        metadata = json.loads(self.metadata.read_bytes())
        applied = metadata["appliedId"]
        self.assertNotEqual(applied, other)
        self.assertEqual(metadata["entries"][-1], {"id": applied, "name": desktop.PROFILE_NAME})
        created = self.library / f"{applied}.json"
        self.assertEqual(json.loads(created.read_bytes())["defaultModelEffort"], "high")
        self.assertEqual(created.stat().st_mode & 0o777, 0o600)
        with desktop._active_profile(self.home) as (active, _):
            self.assertEqual(active.name, created.name)

    def test_install_creates_missing_library(self):
        for path in self.library.iterdir():
            path.unlink()
        self.library.rmdir()
        self.assertTrue(self.install())
        applied = json.loads(self.metadata.read_bytes())["appliedId"]
        self.assertTrue((self.library / f"{applied}.json").is_file())
        self.assertEqual(self.library.stat().st_mode & 0o777, 0o700)

    def test_install_creates_third_party_folder_on_a_new_mac(self):
        support = self.mode.parent
        for path in sorted(support.rglob("*"), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()
        support.rmdir()
        self.running = False
        self.assertFalse(desktop.desktop_sign_in_chosen(self.home))
        self.assertTrue(self.install())
        self.assertEqual(self.events, ["open"])
        self.assertEqual(support.stat().st_mode & 0o777, 0o700)
        self.assertFalse(self.mode.exists())
        applied = json.loads(self.metadata.read_bytes())["appliedId"]
        self.assertEqual(json.loads((self.library / f"{applied}.json").read_bytes())["inferenceProvider"], "gateway")
        # Claude Desktop has not recorded a mode yet, so reasoning effort sync must work right away.
        self.assertTrue(self.sync("low"))

    def test_install_switches_from_sign_in_only_with_consent(self):
        before = self.file.read_bytes()
        self.write(self.mode, {"deploymentMode": "1p", "preferences": {"keep": True}})
        self.assertTrue(desktop.desktop_sign_in_chosen(self.home))
        with self.assertRaises(desktop.DesktopSignInChosen):
            self.install()
        self.assertEqual(self.events, [])
        self.assertEqual(self.file.read_bytes(), before)
        with self.assertRaises(desktop.DesktopProfileRequired):
            self.sync("high")

        self.assertTrue(self.install(switch_from_sign_in=True))
        self.assertEqual(self.events, ["quit", "open"])
        self.assertEqual(json.loads(self.mode.read_bytes()), {"deploymentMode": "3p", "preferences": {"keep": True}})
        self.assertFalse(desktop.desktop_sign_in_chosen(self.home))
        self.assertEqual(json.loads(self.file.read_bytes())["inferenceGatewayApiKey"], "new-local-key")
        self.assertFalse(self.install(switch_from_sign_in=True))

    def test_install_requires_running_gateway(self):
        before = self.file.read_bytes()
        self.ready = False
        with self.assertRaisesRegex(desktop.DesktopSyncError, "gateway stopped"):
            self.install()
        self.assertEqual(self.events, [])
        self.assertEqual(self.file.read_bytes(), before)

if __name__ == "__main__":
    unittest.main()
