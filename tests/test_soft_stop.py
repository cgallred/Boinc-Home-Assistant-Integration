from datetime import timedelta
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, call, patch
from xml.etree.ElementTree import fromstring

from spuelmett_boinc.boinc_control import BoincControl
from spuelmett_boinc.pyboinc.pyboinc.rpc_client import BOINCClientError, Mode, RPCClient


class SoftStopTest(IsolatedAsyncioTestCase):
    def setUp(self):
        self.boinc = BoincControl("boinc.example", "password", 120)
        self.rpc = Mock(spec=RPCClient)
        self.rpc.get_results.return_value = []
        self.rpc.set_run_mode.return_value = True
        self.init_rpc = self.enterContext(
            patch("spuelmett_boinc.boinc_control.init_rpc_client", return_value=self.rpc)
        )

    async def test_idle_update_does_not_connect(self):
        await self.boinc.update()

        self.init_rpc.assert_not_awaited()

    async def test_successful_soft_stop_sends_never_once(self):
        await self.boinc.soft_stop_boinc()
        await self.boinc.update()

        self.assertFalse(self.boinc.soft_stop_state)
        self.rpc.set_run_mode.assert_awaited_once_with(Mode.NEVER, 0)
        self.init_rpc.assert_awaited_once()

    async def test_task_waiting_for_checkpoint_keeps_soft_stop_pending(self):
        self.rpc.get_results.return_value = [
            {
                "project_url": "https://boinc.example/",
                "name": "task",
                "active_task": {
                    "active_task_state": 1,
                    "checkpoint_cpu_time": timedelta(seconds=60),
                    "current_cpu_time": timedelta(seconds=181),
                },
            }
        ]

        await self.boinc.soft_stop_boinc()

        self.assertTrue(self.boinc.soft_stop_state)
        self.rpc.get_results.assert_awaited_once()
        self.rpc.suspend_result.assert_not_awaited()
        self.rpc.set_run_mode.assert_not_awaited()

    async def test_soft_stop_retries_until_run_mode_reply_is_true(self):
        self.rpc.set_run_mode.side_effect = [
            False,
            fromstring("<unexpected><detail/></unexpected>"),
            True,
        ]

        await self.boinc.soft_stop_boinc()
        self.assertTrue(self.boinc.soft_stop_state)
        await self.boinc.update()
        self.assertTrue(self.boinc.soft_stop_state)
        await self.boinc.update()

        self.assertFalse(self.boinc.soft_stop_state)
        self.assertEqual(self.rpc.set_run_mode.await_args_list, [call(Mode.NEVER, 0)] * 3)

    async def test_soft_stop_retries_after_run_mode_raises(self):
        self.rpc.set_run_mode.side_effect = [BOINCClientError("soft stop failed"), True]

        with self.assertRaisesRegex(BOINCClientError, "soft stop failed"):
            await self.boinc.soft_stop_boinc()
        self.assertTrue(self.boinc.soft_stop_state)
        await self.boinc.update()

        self.assertFalse(self.boinc.soft_stop_state)
        self.assertEqual(self.rpc.set_run_mode.await_args_list, [call(Mode.NEVER, 0)] * 2)

    async def test_hard_stop_cancels_before_connect_even_if_run_mode_raises(self):
        self.rpc.set_run_mode.side_effect = [False, BOINCClientError("hard stop failed")]
        await self.boinc.soft_stop_boinc()
        self.assertTrue(self.boinc.soft_stop_state)

        async def connect_after_cancellation(*args):
            self.assertFalse(self.boinc.soft_stop_state)
            return self.rpc

        self.init_rpc.side_effect = connect_after_cancellation
        with self.assertRaisesRegex(BOINCClientError, "hard stop failed"):
            await self.boinc.stop_boinc()
        await self.boinc.update()

        self.assertFalse(self.boinc.soft_stop_state)
        self.assertEqual(self.init_rpc.await_count, 2)
        self.rpc.get_results.assert_awaited_once()
        self.assertEqual(self.rpc.set_run_mode.await_args_list, [call(Mode.NEVER, 0)] * 2)
