"""Unit ID change: planning, execution, verification (simulator + pymodbus reference server)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from modbus_utility.config.device_profiles import (
    AuthConfig,
    DeviceProfile,
    ProcedureStep,
    VerifyConfig,
    load_profile_file,
)
from modbus_utility.core.command_builder import PasswordSpec
from modbus_utility.core.device_id_manager import IdChangeExecutor, PlanError, build_plan, probe_unit
from modbus_utility.core.modbus_client import ModbusClient
from modbus_utility.core.simulator import SimulatedLink, reset_simulation

EXAMPLES = Path(__file__).resolve().parents[1] / "profiles" / "examples"


def example(name: str) -> DeviceProfile:
    return load_profile_file(EXAMPLES / name)[0]


METER = "Example_Unit_ID_in_holding_register.txt"
SECURE = "Example_Password_unlock_then_save.txt"
VENDOR = "Example_Vendor_packet_with_embedded_password.txt"


def simple_profile(**kw) -> DeviceProfile:
    base = dict(name="Test", procedure=[ProcedureStep(type="modbus_write", function=6, register=256,
                                                      values="[NEW_ID:u16]")],
                verify=VerifyConfig(register=256, delay_ms=0, attempts=2))
    base.update(kw)
    return DeviceProfile(**base)


class PlanTests(unittest.TestCase):
    def test_id_validation(self) -> None:
        p = simple_profile()
        for cur, new in ((1, 0), (1, 248), (1, 1), (0, 5), (248, 5)):
            with self.subTest(cur=cur, new=new):
                with self.assertRaises(PlanError):
                    build_plan(p, "rtu", cur, new)
        restricted = simple_profile(new_id_min=10, new_id_max=20)
        with self.assertRaises(PlanError):
            build_plan(restricted, "rtu", 1, 5)
        build_plan(restricted, "rtu", 1, 15)
        # TCP: current ID may be 0-255 (gateway addressing), new ID still 1-247
        build_plan(p, "tcp", 255, 5)

    def test_fc06_and_fc16_frames(self) -> None:
        plan = build_plan(simple_profile(), "rtu", 1, 42)
        self.assertEqual(plan.steps[0].frame.hex(" ").upper(), "01 06 01 00 00 2A 09 E9")
        p16 = simple_profile(procedure=[ProcedureStep(type="modbus_write", function=16, register=10,
                                                      values="[NEW_ID:u16] 00 01")])
        step = build_plan(p16, "tcp", 1, 42).steps[0]
        self.assertEqual(step.pdu.hex(" ").upper(), "10 00 0A 00 02 04 00 2A 00 01")
        self.assertTrue(step.preview("tcp").startswith("?? ?? 00 00 00 0B 01 10"))

    def test_password_required_masked_and_validated(self) -> None:
        p = example(SECURE)
        with self.assertRaises(PlanError) as cm:
            build_plan(p, "rtu", 5, 6)
        self.assertIn("password", str(cm.exception))
        with self.assertRaises(PlanError) as cm:
            build_plan(p, "rtu", 5, 6, "12345678")  # too long for 2 bytes
        self.assertNotIn("12345678", str(cm.exception))
        plan = build_plan(p, "rtu", 5, 6, "BEEF")
        self.assertTrue(plan.sends_password)
        preview = "\n".join(plan.preview_lines())
        self.assertIn("** **", preview)
        self.assertNotIn("BE EF", preview)
        self.assertIn("BE EF", "\n".join(plan.preview_lines(mask=False)))

    def test_protocol_restriction_and_warnings(self) -> None:
        with self.assertRaises(PlanError):
            build_plan(example(VENDOR), "tcp", 17, 18, "1234")
        plan = build_plan(example(METER), "tcp", 1, 2)
        self.assertTrue(any("IP address" in w for w in plan.warnings))
        self.assertTrue(any("EXAMPLE" in w for w in plan.warnings))

    def test_fc06_runtime_size_check(self) -> None:
        p = simple_profile(auth=AuthConfig(method="register_sequence", password=PasswordSpec(encoding="ascii")),
                           procedure=[ProcedureStep(type="modbus_write", function=6, register=1, values="[PASSWORD]")])
        with self.assertRaises(PlanError) as cm:
            build_plan(p, "rtu", 1, 2, "abc")
        self.assertIn("exactly 2", str(cm.exception))


class ExecutorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        reset_simulation()
        self.links = []

    async def asyncTearDown(self) -> None:
        for link in self.links:
            await link.close()
        reset_simulation()

    async def client(self, framing: str) -> ModbusClient:
        link = SimulatedLink(framing)
        await link.open()
        self.links.append(link)
        self.traffic = []
        link.add_traffic_listener(self.traffic.append)
        return ModbusClient(link, framing, 0.2, 9600)

    async def test_register_profile_rtu_and_tcp(self) -> None:
        for framing in ("rtu", "tcp"):
            with self.subTest(framing=framing):
                reset_simulation()
                c = await self.client(framing)
                plan = build_plan(example(METER), framing, 1, 42)
                outcome = await IdChangeExecutor(c, plan).run()
                self.assertTrue(outcome.success, outcome.message)
                self.assertEqual(outcome.state, "verified")
                self.assertFalse(outcome.old_id_answers)
                self.assertTrue((await probe_unit(c, 42, plan.verify)).responded)

    async def test_password_sequence_and_masking(self) -> None:
        c = await self.client("rtu")
        steps = []
        plan = build_plan(example(SECURE), "rtu", 5, 77, "1234")
        outcome = await IdChangeExecutor(c, plan, steps.append).run()
        self.assertEqual(outcome.state, "verified", outcome.message)
        self.assertEqual([s.status for s in steps], ["ok", "ok", "ok"])
        # the password 12 34 never appears unmasked: not in the request, the echoed reply or the traffic
        self.assertEqual(steps[0].request, "05 06 02 00 ** ** 84 81")
        self.assertIn("** **", steps[0].response)
        self.assertNotIn("12 34", steps[0].response)
        for record in self.traffic:
            self.assertNotIn("12 34", record.hex())
        self.assertTrue(any(record.data[4:6] == b"\x12\x34" for record in self.traffic))  # real bytes kept

    async def test_wrong_password_stops_and_reports(self) -> None:
        c = await self.client("rtu")
        plan = build_plan(example(SECURE), "rtu", 5, 77, "9999")
        outcome = await IdChangeExecutor(c, plan).run()
        self.assertEqual(outcome.state, "step-failed")
        self.assertEqual(len(outcome.steps), 1)  # stopped at the unlock step
        self.assertIn("exception", outcome.message.lower())
        self.assertTrue(outcome.old_id_answers)
        self.assertFalse(outcome.new_id_answers)

    async def test_vendor_packet_embedded_password(self) -> None:
        c = await self.client("rtu")
        outcome = await IdChangeExecutor(c, build_plan(example(VENDOR), "rtu", 17, 44, "1234")).run()
        self.assertEqual(outcome.state, "verified", outcome.message)
        reset_simulation()
        c = await self.client("rtu")
        outcome = await IdChangeExecutor(c, build_plan(example(VENDOR), "rtu", 17, 44, "0000")).run()
        self.assertEqual(outcome.state, "step-failed")
        self.assertIn("does not match", outcome.message)

    async def test_no_device_at_current_id(self) -> None:
        c = await self.client("rtu")
        outcome = await IdChangeExecutor(c, build_plan(example(METER), "rtu", 9, 42)).run()
        self.assertEqual(outcome.state, "step-failed")
        self.assertIn("no response", outcome.message)

    async def test_duplicate_probe(self) -> None:
        c = await self.client("rtu")
        plan = build_plan(example(METER), "rtu", 1, 5)
        self.assertTrue((await probe_unit(c, 5, plan.verify)).responded)
        self.assertFalse((await probe_unit(c, 6, plan.verify)).responded)

    async def test_verify_data_mismatch_and_disabled_and_power_cycle(self) -> None:
        c = await self.client("rtu")
        # verify reads register 0 of the NEW id and expects the new ID there: SIM-METER has 100+... -> mismatch
        p = simple_profile(verify=VerifyConfig(register=0, delay_ms=0, expect_values="[NEW_ID:u16]"))
        outcome = await IdChangeExecutor(c, build_plan(p, "rtu", 1, 42)).run()
        self.assertEqual(outcome.state, "verify-failed")
        self.assertIn("expected", outcome.message)

        reset_simulation()
        c = await self.client("rtu")
        p = simple_profile(verify=VerifyConfig(enabled=False))
        outcome = await IdChangeExecutor(c, build_plan(p, "rtu", 1, 42)).run()
        self.assertEqual(outcome.state, "unverified")
        self.assertFalse(outcome.success)

        reset_simulation()
        c = await self.client("rtu")
        p = simple_profile(requires_power_cycle=True)
        executor = IdChangeExecutor(c, build_plan(p, "rtu", 1, 42))
        outcome = await executor.run()
        self.assertEqual(outcome.state, "unverified")
        self.assertIn("power-cycle", outcome.message)
        self.assertTrue((await executor.verify(wait=False)).success)

    async def test_failed_step_after_write_probes_new_id(self) -> None:
        # The write succeeds, but a later read at the OLD id fails: the tool must say the new ID answers.
        c = await self.client("rtu")
        p = simple_profile(procedure=[
            ProcedureStep(type="modbus_write", function=6, register=256, values="[NEW_ID:u16]"),
            ProcedureStep(type="read", function=3, register=0, target="current", timeout_ms=100),
        ])
        outcome = await IdChangeExecutor(c, build_plan(p, "rtu", 1, 42)).run()
        self.assertEqual(outcome.state, "step-failed")
        self.assertTrue(outcome.new_id_answers)
        self.assertTrue(any("now answers" in n for n in outcome.notes))

    async def test_broadcast_and_delay_steps(self) -> None:
        c = await self.client("rtu")
        p = simple_profile(procedure=[
            ProcedureStep(type="modbus_write", function=6, register=256, values="[NEW_ID:u16]", target="broadcast"),
            ProcedureStep(type="delay", delay_ms=50),
        ], verify=VerifyConfig(register=256, delay_ms=0, check_old_id=False))
        steps = []
        outcome = await IdChangeExecutor(c, build_plan(p, "rtu", 1, 99), steps.append).run()
        self.assertEqual([s.status for s in steps], ["sent", "waited"])
        # every simulated device took the broadcast: SIM-METER moved to 99
        self.assertEqual(outcome.state, "verified")
        self.assertEqual(self.traffic[0].data[0], 0)

    async def test_stop_before_first_step(self) -> None:
        c = await self.client("rtu")
        executor = IdChangeExecutor(c, build_plan(example(METER), "rtu", 1, 42))
        executor.stop()
        outcome = await executor.run()
        self.assertEqual(outcome.state, "stopped")
        self.assertIn("No configuration command was sent.", outcome.notes)
        self.assertEqual(self.traffic, [])

    async def test_framing_mismatch(self) -> None:
        c = await self.client("tcp")
        with self.assertRaises(ValueError):
            IdChangeExecutor(c, build_plan(example(METER), "rtu", 1, 2))


class ReferenceServerTests(unittest.IsolatedAsyncioTestCase):
    """Against pymodbus (an independent implementation) a plain register write does NOT change the ID:
    the tool must report the write as accepted but the change as NOT verified."""

    async def test_accepted_write_but_not_verified(self) -> None:
        try:
            from fakes import modbus_tcp_server
        except ImportError:  # pragma: no cover
            self.skipTest("pymodbus not installed")
        from modbus_utility.config.settings import TcpSettings
        from modbus_utility.core.raw_tcp import TcpLink

        async with modbus_tcp_server() as port:
            link = TcpLink(TcpSettings(host="127.0.0.1", port=port, receive_timeout=1.0))
            await link.open()
            try:
                c = ModbusClient(link, "tcp", 1.0)
                p = simple_profile(procedure=[ProcedureStep(type="modbus_write", function=6, register=5,
                                                            values="[NEW_ID:u16]")],
                                   verify=VerifyConfig(register=5, delay_ms=0, attempts=1))
                steps = []
                outcome = await IdChangeExecutor(c, build_plan(p, "tcp", 1, 2), steps.append).run()
                self.assertEqual(steps[0].status, "ok")  # pymodbus accepted the FC06 write
                self.assertEqual(outcome.state, "verify-failed")  # but unit 2 does not answer with data
                self.assertFalse(outcome.success)
                self.assertTrue(outcome.old_id_answers)
                r = await c.read(1, 3, 5, 1)
                self.assertEqual(r.values, [2])  # the register really holds the written value
            finally:
                await link.close()


if __name__ == "__main__":
    unittest.main()
