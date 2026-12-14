import asyncio
import queue
import sys
import unittest
import zlib
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'desktop' / 'windows'))
import app


class MultiHost(unittest.TestCase):
    def test_active_host_limits_reads(self):
        self.run_session(False)

    def test_inactive_host_keeps_session_then_resumes(self):
        self.run_session(True)

    def run_session(self, inactive):
        def reply(value=b"", status=0, error=None):
            return SimpleNamespace(value=value, status=status, protocol_error=error)

        def characteristic(uuid, reads):
            return SimpleNamespace(uuid=uuid, attribute_handle=1,
                read_value_with_cache_mode_async=AsyncMock(side_effect=reads),
                add_value_changed=Mock(return_value=1), remove_value_changed=Mock(),
                write_client_characteristic_configuration_descriptor_async=AsyncMock(return_value=0))

        layout = characteristic(app.LAYOUT,[reply(bytes((0,1))+zlib.compress(b"{}"))])
        state = characteristic(app.STATE,[reply(bytes((1,0,0,0)))]*3)
        keys = characteristic(app.KEYS,[reply(status=1,error=8), reply(status=1,error=8), reply(bytes(8))])
        if not inactive:
            keys.read_value_with_cache_mode_async.side_effect = [reply(bytes(8))]*3
        service = Mock()
        service.open_async = AsyncMock(return_value=0)
        service.get_characteristics_with_cache_mode_async = AsyncMock(return_value=SimpleNamespace(
            status=0, characteristics=[layout,state,keys]))
        device = Mock()
        device.get_gatt_services_for_uuid_with_cache_mode_async = AsyncMock(return_value=SimpleNamespace(
            status=0,services=[service]))
        bt = Mock()
        bt.from_id_async = AsyncMock(return_value=device)
        devices = Mock()
        devices.find_all_async_aqs_filter = AsyncMock(return_value=[SimpleNamespace(name="LiNEA40",id="1")])
        mods = {name: ModuleType(name) for name in ("winrt","winrt.windows","winrt.windows.devices",
                "winrt.windows.devices.bluetooth","winrt.windows.devices.enumeration",
                "winrt.windows.devices.bluetooth.genericattributeprofile")}
        ble = mods["winrt.windows.devices.bluetooth"]
        ble.BluetoothLEDevice = bt
        ble.BluetoothCacheMode = SimpleNamespace(UNCACHED=0,CACHED=1)
        mods["winrt.windows.devices.enumeration"].DeviceInformation = devices
        gatt = mods["winrt.windows.devices.bluetooth.genericattributeprofile"]
        gatt.GattCommunicationStatus = SimpleNamespace(SUCCESS=0,PROTOCOL_ERROR=1,ACCESS_DENIED=2)
        gatt.GattClientCharacteristicConfigurationDescriptorValue = SimpleNamespace(NOTIFY=1)
        gatt.GattOpenStatus = SimpleNamespace(SUCCESS=0,ALREADY_OPENED=1)
        gatt.GattSharingMode = SimpleNamespace(SHARED_READ_AND_WRITE=0)
        events = queue.Queue()
        clock = iter([0,4,8,12] if inactive else [0,3,6,9,12,15,18,21,24,25])
        ticks = []
        def tick():
            ticks.append(next(clock))
            return ticks[-1]
        def prefs():
            if keys.read_value_with_cache_mode_async.await_count == 3:
                raise asyncio.CancelledError
            return True,False
        with patch.dict(sys.modules,mods), patch.object(app,"events",events), patch.object(
                app,"time",SimpleNamespace(monotonic=tick)):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(app.follow(0,prefs))
        records = list(events.queue)
        statuses = [v for k,v in records if k=="key_status"]
        if not inactive:
            self.assertEqual(ticks[-1],25)
            self.assertEqual(state.read_value_with_cache_mode_async.await_count,3)
            self.assertEqual(records.count(("keys_sample",0)),3)
            return
        self.assertEqual(statuses.count("別プロファイル待機"),1)
        self.assertEqual(statuses[-2:],["別プロファイル待機","対応"])
        self.assertIn(("keys_sample",0),records)
        self.assertFalse(any(k=="offline" for k,v in records))
        self.assertEqual(layout.read_value_with_cache_mode_async.await_count,1)
        self.assertEqual(keys.add_value_changed.call_count,1)


if __name__ == "__main__":
    unittest.main()
