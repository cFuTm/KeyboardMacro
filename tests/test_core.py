import json
import unittest
from keyboard_macro.models import Event, Macro, Playlist, Project, edit_delays, playback_plan
from keyboard_macro.recording import Recorder
from keyboard_macro.playback import Player
from keyboard_macro.storage import load_project, save_project
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event as Signal


class CoreTests(unittest.TestCase):
    def test_combo_ignores_repeats_and_balances_pause(self):
        now = [0.0]
        recorder = Recorder(lambda: now[0])
        recorder.start()
        recorder.feed("LCtrl", True)
        now[0] = .025
        recorder.feed("A", True)
        recorder.feed("A", True)
        recorder.pause()
        now[0] = 30
        recorder.resume()
        recorder.feed("A", False)
        recorder.feed("LCtrl", False)
        recorder.feed("B", True)
        self.assertEqual(recorder.stop(), [
            Event("LCtrl", "down"), Event("A", "down", 25),
            Event("A", "up"), Event("LCtrl", "up"),
            Event("B", "down"), Event("B", "up"),
        ])

    def test_batch_delay_preserves_values_and_other_rows(self):
        events = [Event("A", "down", 20), Event("A", "up", 50)]
        edit_delays(events, [0], "disable")
        self.assertEqual(events, [Event("A", "down", 20, False), Event("A", "up", 50)])
        edit_delays(events, [0], "enable")
        edit_delays(events, [0, 1], "adjust", -25)
        self.assertEqual([e.delay_ms for e in events], [0, 25])
        self.assertTrue(events[0].delay_enabled)

    def test_playlist_uses_latest_macro_and_gaps_between_iterations(self):
        a = Macro("A", [Event("A", "down"), Event("A", "up")])
        b = Macro("B", [Event("B", "down"), Event("B", "up")])
        playlist = Playlist("List", [b.id, a.id, b.id], 2, 100)
        project = Project([a, b], [playlist])
        b.events[0].delay_ms = 20
        plan = playback_plan(project, playlist)
        self.assertEqual([step.name for step in plan], ["B", "A", "B"] * 2)
        self.assertEqual([step.gap_ms for step in plan], [0] + [100] * 5)
        self.assertEqual(next(iter(plan)).events[0].delay_ms, 20)

    def test_stop_interrupts_wait_and_releases_key(self):
        sent = []
        down = Signal()
        def send(key, action):
            sent.append((key, action))
            down.set()
        macro = Macro("Hold", [Event("LCtrl", "down"), Event("LCtrl", "up", 60_000)])
        player = Player(send)
        player.start(playback_plan(Project([macro]), macro))
        self.assertTrue(down.wait(2))
        player.stop()
        self.assertTrue(player.join(2))
        self.assertEqual(sent, [("LCtrl", "down"), ("LCtrl", "up")])

    def test_disabled_delay_is_skipped(self):
        sent = []
        macro = Macro("Tap", [Event("A", "down", 60000, False), Event("A", "up")])
        player = Player(lambda key, action: sent.append((key, action)))
        player.start(playback_plan(Project([macro]), macro))
        self.assertTrue(player.join(2))
        self.assertEqual(sent, [("A", "down"), ("A", "up")])

    def test_send_failure_releases_held_modifier(self):
        sent = []

        def send(key, action):
            if key == "A":
                raise OSError("input failed")
            sent.append((key, action))

        macro = Macro("Combo", [
            Event("LCtrl", "down"), Event("A", "down"),
            Event("A", "up"), Event("LCtrl", "up"),
        ])
        player = Player(send)
        player.start(playback_plan(Project([macro]), macro))
        self.assertTrue(player.join(2))
        self.assertEqual(sent, [("LCtrl", "down"), ("LCtrl", "up")])
        self.assertEqual(player.status()[2], "input failed")

    def test_missing_release_is_reported_before_playback(self):
        macro = Macro("Combo", [Event("LCtrl", "down")])
        with self.assertRaisesRegex(ValueError, "LCtrl"):
            playback_plan(Project([macro]), macro)

    def test_project_roundtrip(self):
        a = Macro("宏", [Event("A", "down", 20, False), Event("A", "up")])
        project = Project([a], [Playlist("顺序", [a.id, a.id])])
        with TemporaryDirectory() as folder:
            path = Path(folder) / "project.json"
            save_project(path, project)
            self.assertEqual(load_project(path), project)

    def test_action_defaults_wait_and_custom_delay(self):
        macro = Macro("Mixed", [
            Event("A", "down", 100, use_default_delay=True),
            Event(None, "wait", 80, use_default_delay=True),
            Event("A", "up", 60),
        ])
        project = Project([macro], default_delays={"down": 3, "up": 4, "wait": 5})
        plan = playback_plan(project, macro)
        self.assertEqual([event.delay_ms for event in next(iter(plan)).events], [3, 5, 60])
        self.assertEqual(macro.events[0].delay_ms, 100)
        sent = []
        player = Player(lambda *event: sent.append(event))
        player.start(plan)
        self.assertTrue(player.join(2))
        self.assertEqual(sent, [("A", "down"), ("A", "up")])
        self.assertEqual(player.status()[1].event_index, 3)

    def test_macro_range_tracks_contiguous_numbers_after_deletion(self):
        a, b, c = Macro("A"), Macro("B"), Macro("C")
        playlist = Playlist("List", [c.id, b.id, a.id, c.id])
        project = Project([a, b, c], [playlist])
        project.remove_macro(b.id)
        project.add_macro(Macro("D"))
        self.assertEqual([(macro.number, macro.name) for macro in project.macros_in_range("2-3")],
                         [(2, "C"), (3, "D")])
        self.assertEqual(playlist.macro_ids, [c.id, a.id, c.id])
        with self.assertRaises(ValueError):
            project.macros_in_range("4-2")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "project.json"
            save_project(path, project)
            loaded = load_project(path)
            self.assertEqual(loaded, project)
            loaded.remove_macro(loaded.macros[-1].id)
            loaded.add_macro(Macro("E"))
            self.assertEqual(loaded.macros[-1].number, 3)

    def test_load_v2_closes_number_gaps_and_preserves_playlist_ids(self):
        a, b = Macro("A"), Macro("B")
        playlist = Playlist("List", [b.id, a.id])
        with TemporaryDirectory() as folder:
            path = Path(folder) / "project.json"
            save_project(path, Project([a, b], [playlist]))
            data = json.loads(path.read_text(encoding="utf-8"))
            data["macros"][1]["number"] = 5
            data["next_macro_number"] = 9
            path.write_text(json.dumps(data), encoding="utf-8")
            loaded = load_project(path)
            loaded.add_macro(Macro("C"))
            self.assertEqual([macro.number for macro in loaded.macros], [1, 2, 3])
            self.assertEqual(loaded.playlists[0].macro_ids, [b.id, a.id])

    def test_load_v1_keeps_recorded_delays_and_assigns_numbers(self):
        old_project = {
            "version": 1,
            "macros": [{
                "id": "old-macro", "name": "Old macro",
                "created_at": "2026-01-01T00:00:00+00:00",
                "modified_at": "2026-01-01T00:00:00+00:00",
                "events": [{"key": "A", "action": "down", "delay_ms": 543, "delay_enabled": False},
                           {"key": "A", "action": "up", "delay_ms": 341, "delay_enabled": True}],
            }],
            "playlists": [{"id": "old-list", "name": "Old list", "macro_ids": ["old-macro"]}],
        }
        with TemporaryDirectory() as folder:
            path = Path(folder) / "project.json"
            path.write_text(json.dumps(old_project), encoding="utf-8")
            project = load_project(path)
            self.assertEqual(project.macros[0].number, 1)
            project.default_delays["down"] = 888
            plan = playback_plan(project, project.playlists[0])
            self.assertEqual(next(iter(plan)).events[0], Event("A", "down", 543, False))
            save_project(path, project)
            self.assertEqual(load_project(path), project)


if __name__ == "__main__":
    unittest.main()
