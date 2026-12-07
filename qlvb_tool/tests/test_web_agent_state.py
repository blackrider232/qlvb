import os
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)


class _SyncThread:
    def __init__(self, target=None, args=(), kwargs=None, daemon=None, **_extra):
        self._target = target
        self._args = args or ()
        self._kwargs = kwargs or {}

    def start(self):
        if self._target:
            self._target(*self._args, **self._kwargs)


class TestWebAgentState(unittest.TestCase):
    def _make_state(self, tmpdir: str):
        import web_agent

        with patch.object(web_agent, "get_app_data_dir", return_value=tmpdir), patch.object(
            web_agent, "NativeDialogHelper", return_value=MagicMock()
        ), patch.object(web_agent, "cleanup_stale_temp_files", return_value=None), patch.object(
            web_agent.QLVBWebAgentState, "check_ai_connection_async", return_value=None
        ):
            state = web_agent.QLVBWebAgentState()
            state.save_settings = MagicMock()
            state._ensure_browser_started = MagicMock()
            state.browser_ctrl = MagicMock()
            state.browser_ctrl._context_closed = False
            state.browser_ctrl.is_logged_in.return_value = True
            return web_agent, state

    def test_check_single_count_tracks_criteria_and_resets_when_switching_project(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            web_agent, state = self._make_state(tmpdir)

            state.browser_ctrl.check_tra_cuu_and_collect_rows.return_value = (
                True,
                1,
                [{"so_ky_hieu": "10/QD-UBND", "ngay": "01/06/2026", "trich_yeu": "Du an A"}],
                False,
            )
            with patch.object(web_agent.threading, "Thread", _SyncThread):
                state.check_single_count(
                    kw="Du an A", so_kh="", agency="", from_d="", to_d="", out_dir=tmpdir
                )

            snap1 = state.get_status_snapshot()
            self.assertEqual(snap1["state"]["single_step"], 3)
            self.assertEqual(snap1["state"]["single_criteria"]["keyword"], "Du an A")
            self.assertIsNotNone(snap1["state"]["single_crosscheck"])
            self.assertEqual(
                snap1["state"]["single_crosscheck"]["criteria"]["keyword"], "Du an A"
            )

            # Kiểm tra đổi sang dự án B sẽ xóa báo cáo đối chiếu cũ nếu chưa check xong hoặc đổi tiêu chí khi tải
            state.is_running = False
            with patch.object(web_agent.threading, "Thread", return_value=MagicMock()):
                ok, _ = state.start_single_download(
                    kw="Du an B",
                    so_kh="",
                    agency="",
                    from_d="",
                    to_d="",
                    out_dir=tmpdir,
                    naming_fmt="",
                    use_ai=False,
                )
            self.assertTrue(ok)
            self.assertIsNone(state.single_crosscheck)
            self.assertEqual(state.single_criteria["keyword"], "Du an B")

    def test_stale_background_check_is_discarded_after_reset(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            web_agent, state = self._make_state(tmpdir)

            # Chạy check cho dự án A, nhưng ngay trước khi kết thúc thì user bấm reset (tăng _single_check_seq)
            def _slow_collect(*args, **kwargs):
                state._single_check_seq += 1
                state.single_criteria = None
                state.single_crosscheck = None
                state.single_step = 2
                return (
                    True,
                    5,
                    [{"so_ky_hieu": "99/QD-UBND", "ngay": "01/06/2026", "trich_yeu": "Du an A"}],
                    False,
                )

            state.browser_ctrl.check_tra_cuu_and_collect_rows.side_effect = _slow_collect
            with patch.object(web_agent.threading, "Thread", _SyncThread):
                state.check_single_count(
                    kw="Du an A", so_kh="", agency="", from_d="", to_d="", out_dir=tmpdir
                )

            self.assertIsNone(state.single_crosscheck)
            self.assertIsNone(state.single_criteria)
            self.assertEqual(state.single_step, 2)


if __name__ == "__main__":
    unittest.main()
