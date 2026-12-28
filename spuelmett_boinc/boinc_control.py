"""Boinc Control integration logic."""

from __future__ import annotations

from asyncio import LimitOverrunError, timeout
from datetime import timedelta
import logging
from xml.etree.ElementTree import ParseError

from .const import GPU_MODE, GPU_SUSPEND_REASON, TASK_MODE, TASK_SUSPEND_REASON
from .pyboinc.pyboinc import init_rpc_client
from .pyboinc.pyboinc.rpc_client import Mode, RPCClient

_LOGGER = logging.getLogger(__name__)


class BoincControl:
    def __init__(self, host: str, password: str, checkpoint_time: int) -> None:
        self.current_soft_stop_state = False
        self.host = host
        self.password = password
        self.checkpoint_time = checkpoint_time
        self.rpc_client = None

    async def connect(self):
        self.rpc_client = await self._connect_rpc_client()

    async def _connect_rpc_client(self) -> RPCClient:
        rpc_client = await init_rpc_client(self.host, self.password)
        await rpc_client.authorize()
        return rpc_client

    def set_checkpoint_time(self, checkpoint_time):
        self.checkpoint_time = checkpoint_time

    @property
    def soft_stop_state(self):
        return self.current_soft_stop_state

    async def start_boinc(self):
        await self.connect()
        self.current_soft_stop_state = False
        await self.resume_all_task()
        await self.rpc_client.set_run_mode(Mode.AUTO, 0)

    async def stop_boinc(self):
        self.current_soft_stop_state = False
        await self.connect()
        await self.rpc_client.set_run_mode(Mode.NEVER, 0)

    async def soft_stop_boinc(self):
        self.current_soft_stop_state = True
        await self.update()

    async def start_gpu(self):
        await self.connect()
        await self.rpc_client.set_gpu_mode(Mode.AUTO, 0)

    async def stop_gpu(self):
        await self.connect()
        await self.rpc_client.set_gpu_mode(Mode.NEVER, 0)

    async def update(self):
        # Do nothing if it should not stop
        if self.current_soft_stop_state is False:
            return

        await self.connect()

        one_task_running = False  # Default

        results = await self.rpc_client.get_results()
        for result in results:
            # check if the result is an active task
            if "active_task" in result:
                active_task = result["active_task"]
                checkpoint_cpu_time = active_task["checkpoint_cpu_time"]
                current_cpu_time = active_task["current_cpu_time"]
                project_url = result["project_url"]
                name = result["name"]

                # Pause waiting tasks immediately
                task_state = active_task["active_task_state"]
                if task_state == 0:
                    # resume waiting
                    await self.rpc_client.suspend_result(project_url, name)
                    continue

                # Check if last checkpoint was longer ago than the configured value
                if current_cpu_time - checkpoint_cpu_time < timedelta(
                    seconds=self.checkpoint_time
                ):
                    # Suspend task
                    await self.rpc_client.suspend_result(project_url, name)
                else:
                    one_task_running = True

        # if all task are suspended set run mode to suspend
        if one_task_running is False:
            reply = await self.rpc_client.set_run_mode(Mode.NEVER, 0)
            if reply is True:
                self.current_soft_stop_state = False

    async def resume_all_task(self):
        results = await self.rpc_client.get_results()

        # if no task are there, results is a string
        if results == "\n":
            return

        for result in results:
            project_url = result["project_url"]
            name = result["name"]
            await self.rpc_client.resume_result(project_url, name)

    async def get_results_and_status(self):
        rpc_client = await self._connect_rpc_client()
        results = await rpc_client.get_results()
        try:
            async with timeout(10):
                status = await rpc_client.get_cc_status()
        except (OSError, EOFError, LimitOverrunError, ParseError, ValueError) as err:
            _LOGGER.warning(
                "Could not read BOINC client status from %s: %s",
                self.host,
                str(err) or type(err).__name__,
            )
            return results, {}

        codes: dict[str, int] = {}
        for key in (TASK_MODE, TASK_SUSPEND_REASON, GPU_MODE, GPU_SUSPEND_REASON):
            code = status.get(key) if isinstance(status, dict) else None
            if type(code) is int:
                codes[key] = code
            else:
                _LOGGER.warning("Missing or invalid BOINC %s from %s", key, self.host)
        return results, codes

    def get_running_task_count(self, results):
        # if no task are there, results is a string
        if results == "\n":
            return 0

        count = 0
        for result in results:
            # check if running
            if "active_task" not in result:
                continue

            # active task is 1, otherwise it is 0
            activeState = result["active_task"]["active_task_state"]
            if activeState == 1:
                count += 1

        return count

    def get_total_task_count(self, results):
        # if no task are there, results is a string
        if results == "\n":
            return 0

        return len(results)

    def average_progress_rate(self, results):
        total_active_tasks = 0
        total_progress_rate = 0

        for result in results:
            if "active_task" not in result:
                continue

            if "progress_rate" not in result["active_task"]:
                continue

            total_progress_rate += result["active_task"]["progress_rate"]
            total_active_tasks += 1

        if total_active_tasks == 0:
            return 0

        return total_progress_rate / total_active_tasks
