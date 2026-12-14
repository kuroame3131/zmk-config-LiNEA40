import asyncio
from datetime import datetime, timedelta
import tempfile
import ctypes
from ctypes import wintypes
import multiprocessing as mp
from contextlib import suppress
import json
import queue
import threading
import time
import tkinter as tk
import zlib
from pathlib import Path
from tkinter import ttk
from uuid import UUID
import struct
import os
import sqlite3
from inertia import Inertia
from key_usage import KeyUsage, UsageWindow
from trainer import Trainer
from coach import Coach

HERE = Path(__file__).resolve().parent
SERVICE, STATE, LAYOUT, KEYS, MOTION = [UUID(f"49eb91c{n}-1596-43d0-b6d4-e490c1626fc1") for n in range(5)]
events = queue.Queue()
want_practice = threading.Event()
want_effects = threading.Event()
want_keys = threading.Event()
want_keys.set()
want_record = threading.Event()
want_motion = threading.Event()




class Diagnostics:
    """Store only transport timings and counters, never event payloads."""
    def __init__(self, folder):
        self.folder = folder / "diagnostics"
        self.day = None
        self.next_summary = 0
        self.read_count = self.read_total = self.read_peak = self.ui_peak = 0
        self.mismatches = self.errors = 0
        self.write("アプリ起動")

    def write(self, label):
        now = datetime.now()
        with suppress(OSError):
            if self.day != now.date():
                self.folder.mkdir(parents=True, exist_ok=True)
                cutoff = (now.date()-timedelta(days=6)).isoformat()
                for path in self.folder.glob("????-??-??.log"):
                    if path.stem < cutoff:
                        path.unlink(missing_ok=True)
                self.day = now.date()
            with (self.folder / f"{self.day}.log").open("a",encoding="utf-8") as log:
                log.write(f"{now:%H:%M:%S} {label}\n")

    def sample(self, elapsed):
        self.read_count += 1
        self.read_total += elapsed
        self.read_peak = max(self.read_peak, elapsed)
        if elapsed >= 500:
            self.write(f"Bluetooth読み取り遅延 {elapsed} ms")

    def flush(self, now):
        if now < self.next_summary:
            return
        self.next_summary = now + 60
        if self.day != datetime.now().date():
            self.write("日付変更")
        if self.read_count or self.mismatches or self.errors or self.ui_peak >= 200:
            mean = self.read_total // max(1,self.read_count)
            self.write(f"読取 {self.read_count}回 平均 {mean}ms 最大 {self.read_peak}ms "
                       f"通信エラー {self.errors}回 通知不一致 {self.mismatches}回 画面処理遅延最大 {self.ui_peak}ms")
        self.read_count = self.read_total = self.read_peak = self.ui_peak = self.mismatches = self.errors = 0


class WorkerEvents:
    def __init__(self, pipe):
        self.pipe = pipe
        self.lock = threading.Lock()

    def put(self, event):
        with self.lock, suppress(BrokenPipeError, EOFError, OSError):
            self.pipe.send(event)


class Preferences:
    def __init__(self, pipe, enabled):
        self.pipe, self.enabled = pipe, enabled

    def get(self):
        while self.pipe.poll():
            self.enabled = self.pipe.recv()
        return self.enabled


def preferences():
    return want_keys.is_set() or want_record.is_set() or want_effects.is_set() or want_practice.is_set(), want_motion.is_set()


def ble_worker(pipe, enabled, attempt):
    global events
    events = WorkerEvents(pipe)
    settings = Preferences(pipe, enabled)
    try:
        asyncio.run(follow(attempt, settings.get))
    except Exception as exc:
        events.put(("offline", "Bluetooth接続エラー · " + str(exc)))
    finally:
        pipe.close()


class Connection:
    """Keep Windows driver calls outside Tk, including cancellation and cleanup."""
    def __init__(self, root):
        self.root = root
        self.process = self.pipe = None
        self.attempt = 0
        self.next_try = 0
        self.last_tick = time.time()
        self.enabled = preferences()
        self.status = "機器を検索中"
        self.motion_until = 0
        self.timer = root.after(0, self.tick)

    def retire(self):
        if self.pipe:
            self.pipe.close()
            self.pipe = None
        if self.process is not None and self.process.is_alive():
            self.process.kill()

    def reconnect(self):
        self.retire()
        self.next_try = 0
        events.put(("offline", "再接続中"))

    def close(self):
        self.root.after_cancel(self.timer)
        self.retire()
        self.root.destroy()

    def start(self):
        ctx = mp.get_context("spawn")
        pipe, child = ctx.Pipe()
        self.enabled = preferences()
        proc = ctx.Process(target=ble_worker, args=(child, self.enabled, self.attempt), daemon=True)
        try:
            proc.start()
        except Exception:
            pipe.close()
            raise
        finally:
            child.close()
        self.process, self.pipe = proc, pipe
        self.attempt += 1
        self.status = "機器を検索中"
        self.deadline = time.monotonic() + 25
        events.put(("offline", self.status))

    def tick(self):
        now = time.monotonic()
        wall = time.time()
        if abs(wall - self.last_tick) > 20:
            self.reconnect()
        self.last_tick = wall
        try:
            if self.process is not None and not self.pipe and not self.process.is_alive():
                self.process.join(0)
                self.process.close()
                self.process = None
            if self.process is None and now >= self.next_try:
                self.start()
            if self.pipe:
                for _ in range(256):
                    if not self.pipe.poll():
                        break
                    kind, value = self.pipe.recv()
                    if kind == "motion":
                        self.motion_until = now + 0.4
                    if kind == "pulse":
                        self.status = "レイヤー状態を確認中"
                    if kind in ("stage", "pulse", "layout"):
                        self.deadline = now + 25
                    if kind == "stage":
                        self.status = value
                        events.put(("offline", value))
                    elif kind == "offline" or kind == "missing":
                        self.next_try = float("inf") if kind == "missing" else now + 4
                        events.put(("offline", value))
                        self.retire()
                        break
                    elif kind != "pulse":
                        events.put((kind, value))
                if self.pipe and self.enabled != preferences():
                    self.enabled = preferences()
                    self.pipe.send(self.enabled)
                if self.pipe and now >= self.deadline:
                    raise TimeoutError(self.status + " · 応答待ちがタイムアウト")
        except (OSError, EOFError, RuntimeError) as exc:
            self.retire()
            self.next_try = now + 4
            events.put(("offline", (str(exc) or "Bluetooth接続終了") + " · 自動再試行"))
        self.timer = self.root.after(12 if now < self.motion_until else 50, self.tick)


async def follow(attempt=0, get_preferences=preferences):
    try:
        from winrt.windows.devices.bluetooth import BluetoothLEDevice, BluetoothCacheMode
        from winrt.windows.devices.enumeration import DeviceInformation
        from winrt.windows.devices.bluetooth.genericattributeprofile import (
            GattClientCharacteristicConfigurationDescriptorValue as CCC, GattCommunicationStatus,
            GattOpenStatus, GattSharingMode)
    except ImportError:
        events.put(("missing", "手動プレビュー · 実機接続は Setup.cmd を実行"))
        return
    uncached = BluetoothCacheMode.UNCACHED

    def require(result, operation):
        if result.status != GattCommunicationStatus.SUCCESS:
            raise OSError(f"{operation}: {result.status.name}")
        return result

    async def read(characteristic):
        label = {LAYOUT: "配列", STATE: "レイヤー", KEYS: "押下状態"}[characteristic.uuid]
        started = asyncio.get_running_loop().time()
        result = await characteristic.read_value_with_cache_mode_async(uncached)
        events.put(("read_ms", round((asyncio.get_running_loop().time()-started)*1000)))
        # The firmware deliberately refuses key snapshots from an inactive host.
        # Preserve its existing GATT session instead of rediscovering every service.
        if (characteristic.uuid == KEYS and result.status == GattCommunicationStatus.PROTOCOL_ERROR
                and result.protocol_error == 0x08):  # ATT insufficient authorization
            return None
        require(result, f"{label}の読み取り (0x{characteristic.attribute_handle:04X})")
        return bytes(result.value)

    while True:
        device = service = char = token = keys = keys_token = None
        motion = motion_token = None
        gate = [True]
        try:
            selector = BluetoothLEDevice.get_device_selector_from_pairing_state(True)
            paired = await DeviceInformation.find_all_async_aqs_filter(selector)
            matches = [item for item in paired if "linea40" in item.name.lower()]
            info = matches[attempt % len(matches)] if matches else None
            if info is None:
                raise OSError("WindowsのBluetooth設定でLiNEA40をペアリングしてください")
            events.put(("stage", "LiNEA40 に接続中"))
            device = await BluetoothLEDevice.from_id_async(info.id)
            if not device:
                raise OSError("LiNEA40 に接続できません")
            events.put(("stage", "通知サービスを検索中"))
            services = require(await device.get_gatt_services_for_uuid_with_cache_mode_async(SERVICE, uncached),
                               "通知サービス検索").services
            if not services:
                raise OSError("通知サービス待機中 · 右手のファームを確認")
            service = services[0]
            opened = await service.open_async(GattSharingMode.SHARED_READ_AND_WRITE)
            if opened not in (GattOpenStatus.SUCCESS, GattOpenStatus.ALREADY_OPENED):
                raise OSError(f"通知サービスの共有オープン: {opened.name}")
            events.put(("stage", "配列を受信中"))
            result = await service.get_characteristics_with_cache_mode_async(uncached)
            if result.status == GattCommunicationStatus.ACCESS_DENIED:
                result = await service.get_characteristics_with_cache_mode_async(BluetoothCacheMode.CACHED)
            chars = require(result, "特性一覧の取得").characteristics
            blocks = {}
            total = 0
            for item in chars:
                if item.uuid == LAYOUT:
                    buf = await read(item)
                    index, total = buf[:2]
                    blocks[index] = buf[2:]
                elif item.uuid == KEYS:
                    keys = item
                elif item.uuid == MOTION:
                    motion = item
                elif item.uuid == STATE:
                    char = item
            if not char or not total or sorted(blocks) != list(range(total)):
                raise ValueError("配列データが不完全です")
            model = json.loads(zlib.decompress(b"".join(blocks[i] for i in range(total))))
            events.put(("layout", model))
            version = [0]

            def notify(sender, args, active=gate, seq=version):
                if active[0]:
                    seq[0] += 1
                    events.put(("layer_event", (int.from_bytes(bytes(args.characteristic_value), "little"), time.monotonic())))

            events.put(("stage", "レイヤー通知を登録中"))
            token = char.add_value_changed(notify)
            status = await char.write_client_characteristic_configuration_descriptor_async(CCC.NOTIFY)
            if status != GattCommunicationStatus.SUCCESS:
                raise OSError(f"レイヤー通知の登録: {status.name}")
            keys_version = [0]

            def notify_keys(sender, args, active=gate, seq=keys_version):
                if active[0]:
                    value = bytes(args.characteristic_value)
                    if len(value) == 4 and value[0] == 0xa1:
                        events.put(("resolved", tuple(value[1:])))
                    elif len(value) == 8:
                        seq[0] += 1
                        events.put(("keys", (int.from_bytes(value, "little"), time.monotonic())))

            events.put(("key_status", "対応" if keys is not None else "右手FW更新"))
            next_read = 0
            profile_waiting = False
            next_subscribe = 0
            events.put(("motion_support", motion is not None))
            motion_retry = 0

            def on_motion(sender, args):
                data = bytes(args.characteristic_value)
                if gate[0] and len(data) == 9:
                    events.put(("motion", (*struct.unpack("<IhhB", data), time.monotonic())))

            while True:
                now = time.monotonic()
                keys_on, inertia_on = get_preferences()
                if motion is not None and inertia_on and motion_token is None and now >= motion_retry:
                    try:
                        motion_token = motion.add_value_changed(on_motion)
                        ok = await motion.write_client_characteristic_configuration_descriptor_async(CCC.NOTIFY)
                        if ok != GattCommunicationStatus.SUCCESS:
                            raise OSError(ok.name)
                        events.put(("motion_ready", True))
                    except Exception:
                        if motion_token is not None:
                            motion.remove_value_changed(motion_token)
                        motion_token = None
                        events.put(("motion_ready", False))
                        motion_retry = now + 3
                elif not inertia_on and motion_token is not None:
                    await motion.write_client_characteristic_configuration_descriptor_async(CCC.NONE)
                    motion.remove_value_changed(motion_token)
                    motion_token = None
                if keys is not None and keys_on and keys_token is None and now >= next_subscribe:
                    try:
                        events.put(("keys_reset", None))
                        keys_token = keys.add_value_changed(notify_keys)
                        ok = await keys.write_client_characteristic_configuration_descriptor_async(CCC.NOTIFY)
                        if ok != GattCommunicationStatus.SUCCESS:
                            raise OSError(str(ok))
                        events.put(("key_status", "対応"))
                        profile_waiting = False
                        next_read = 0
                    except Exception:
                        if keys_token is not None:
                            keys.remove_value_changed(keys_token)
                        keys_token = None
                        next_subscribe = now + 3
                        events.put(("key_status", "通知未接続"))
                elif keys_token is not None and not keys_on:
                    await keys.write_client_characteristic_configuration_descriptor_async(CCC.NONE)
                    keys.remove_value_changed(keys_token)
                    keys_token = None
                    events.put(("keys_sample", 0))
                if now < next_read:
                    await asyncio.sleep(0.12)
                    continue
                # Notifications carry live input. Keep the fallback below the 25s watchdog.
                next_read = now + (12 if keys_token is not None else 3)
                before = version[0]
                value = await read(char)
                if len(value) != 4:
                    raise ValueError("レイヤー状態を取得できません")
                events.put(("pulse", None))
                if keys is not None:
                    before_keys = keys_version[0]
                    sample = await read(keys)
                    if sample is None:
                        next_read = now + 3
                        if not profile_waiting and keys_version[0] == before_keys:
                            profile_waiting = True
                            events.put(("keys_reset", None))
                            events.put(("key_status", "別プロファイル待機"))
                        continue
                    if profile_waiting:
                        profile_waiting = False
                        events.put(("key_status", "対応"))
                    if version[0] == before:
                        events.put(("mask", int.from_bytes(value, "little")))
                    if keys_token is not None and keys_version[0] == before_keys and len(sample) == 8:
                        events.put(("keys_sample", int.from_bytes(sample, "little")))
                elif version[0] == before:
                    events.put(("mask", int.from_bytes(value, "little")))
        except Exception as exc:
            events.put(("offline", "未接続 · " + str(exc)))
            return
        finally:
            gate[0] = False
            for obj, action, args in ((motion, "remove_value_changed", (motion_token,)),
                                      (keys, "remove_value_changed", (keys_token,)),
                                      (char, "remove_value_changed", (token,)),
                                      (service, "close", ()), (device, "close", ())):
                if obj is not None and None not in args:
                    with suppress(Exception):
                        getattr(obj, action)(*args)
        return


LABELS = json.loads((HERE / "jis_labels.json").read_text("utf-8"))
BINDINGS = LABELS["raw_binding_map"]
KEYCODES = LABELS["zmk_keycode_map"]
MODS = {"LS": "Sft", "LC": "Ctl", "LG": "Gui", "LA": "Alt"}


def layer_name(name):
    return "Base" if name == "default_layer" else name.title() if name.isupper() else name


def short(code):
    if "kp " + code in BINDINGS:
        return BINDINGS["kp " + code]
    if code in KEYCODES:
        return KEYCODES[code]
    for prefix, label in MODS.items():
        if code.startswith(prefix + "(") and code.endswith(")"):
            return label + "+" + short(code[len(prefix)+1:-1])
    if code.startswith("N") and code[1:].isdigit():
        return code[1:]
    return code


def caption(key, layers):
    if key.startswith("mo ") and key[3:].isdigit() and int(key[3:]) < len(layers):
        return layer_name(layers[int(key[3:])][0])
    if key in BINDINGS:
        return BINDINGS[key]
    op, *args = key.split()
    if op in ("none", "trans"):
        return "—" if op == "none" else "▽"
    if op in ("mt", "lt") and len(args) == 2:
        hold, tap = args
        if op == "lt" and hold.isdigit() and int(hold) < len(layers):
            hold = layer_name(layers[int(hold)][0])
        return short(tap) + "\n" + short(hold)
    if op == "bt":
        return "BT\n" + args[1] if args[0] == "BT_SEL" else " ".join(args).replace("_", " ")
    return " ".join(short(v) for v in (args if op in ("kp","mkp") else [op] + args))


def rotary(model, active):
    entries = model.get("encoders")
    if entries is None:
        return None
    for i in active:
        if entries[i]:
            args = entries[i][1:]
            if len(args) == 2:
                labels = {"SCRL_DOWN": "スクロール↓", "SCRL_UP": "スクロール↑"}
                return [labels.get(a, short(a)) for a in args]
            return [" ".join(entries[i]), "設定を確認"]
    return ["割当なし", "割当なし"]


def apply_title_bar(root):
    # Tk's content HWND is a child of the actual decorated window.
    get_ancestor = ctypes.windll.user32.GetAncestor
    get_ancestor.argtypes = (wintypes.HWND, wintypes.UINT)
    get_ancestor.restype = wintypes.HWND
    hwnd = get_ancestor(root.winfo_id(), 2)  # GA_ROOT
    if not hwnd:
        return
    try:
        set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
    except (AttributeError, OSError):
        return
    set_attribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    set_attribute.restype = ctypes.c_long
    # Older builds can support dark mode without supporting explicit caption colors.
    for attribute, value in ((20, 1), (35, 0x221c19), (36, 0xf6f2ee)):
        data = wintypes.DWORD(value)  # COLORREF uses 0x00BBGGRR.
        set_attribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data))


def apply_theme(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    root.bind("<Map>", lambda event: apply_title_bar(root) if event.widget is root else None, add="+")
    bg, panel, edge = "#191c22", "#282d36", "#414955"
    ink, muted, accent = "#eef2f6", "#b3bdca", "#8eddec"
    style.configure(".", background=bg, foreground=ink, font=("Yu Gothic UI", 9),
                    bordercolor=edge, lightcolor=bg, darkcolor=bg, focuscolor=accent)
    root.option_add("*Text.selectBackground", "#305564")
    root.option_add("*Text.selectForeground", ink)
    root.option_add("*Text.inactiveSelectBackground", "#374956")
    style.configure("Treeview", background=panel, fieldbackground=panel, foreground=ink,
                    bordercolor=edge, rowheight=23)
    style.map("Treeview", background=[("selected", "#305564")], foreground=[("selected", ink)])
    style.configure("Treeview.Heading", background="#303844", foreground=ink,
                    lightcolor=edge, darkcolor=edge, padding=(4, 2))
    style.map("Treeview.Heading", background=[("pressed", "#374956"), ("active", "#384653")])
    style.configure("TButton", background=panel, padding=(10, 4), relief="flat")
    style.map("TButton", background=[("pressed", "#374956"), ("active", "#353e49")],
              foreground=[("disabled", "#929aa6")])
    style.configure("Nav.TButton", foreground=accent)
    style.configure("TCheckbutton", indicatorbackground=panel, padding=3)
    style.map("TCheckbutton", background=[("active", bg)],
              indicatorbackground=[("selected", "#368297")], foreground=[("disabled", muted)])
    style.configure("TCombobox", arrowsize=12, padding=3, arrowcolor=ink, background=panel)
    style.map("TCombobox", fieldbackground=[("readonly", panel), ("disabled", bg)],
              foreground=[("readonly", ink), ("disabled", muted)],
              selectbackground=[("readonly", panel)], selectforeground=[("readonly", ink)])
    root.option_add("*TCombobox*Listbox.background", panel)
    root.option_add("*TCombobox*Listbox.foreground", ink)
    root.option_add("*TCombobox*Listbox.selectBackground", "#305564")
    root.option_add("*TCombobox*Listbox.selectForeground", ink)
    style.configure("Vertical.TScrollbar", troughcolor=bg, background=panel, arrowcolor=ink)
    style.map("Vertical.TScrollbar", background=[("pressed", "#374956"), ("active", "#353e49")])
    style.layout("Tab.TRadiobutton", style.layout("Toolbutton"))
    style.configure("Tab.TRadiobutton", padding=(7,4), background=bg, foreground=muted)
    style.map("Tab.TRadiobutton", background=[("selected", "#29404a"), ("active", panel)],
              foreground=[("selected", accent)])


class Overlay:
    def __init__(self, root):
        self.root = root
        folder = Path(os.environ["LOCALAPPDATA"])/"LiNEA40-Overlay"
        self.diagnostics = Diagnostics(folder)
        self.poll_due = None
        self.waiting = False
        self.last_keys = None
        self.cached_layout = folder / "last-layout.json"
        self.snapshot = json.loads((HERE/"preview.json").read_text("utf-8"))
        self.model = self.snapshot
        with suppress(OSError, ValueError, TypeError, KeyError):
            cached = json.loads(self.cached_layout.read_text("utf-8"))
            if (cached["positions"] == self.snapshot["positions"] and cached["layers"]
                    and all(len(keys) == len(cached["positions"]) for _,keys in cached["layers"])):
                self.model = cached
        self.key_shapes = {}
        self.pressed = 0
        self.flash_until = {}
        self.paint_mask = 0
        self.mask = 1
        self.live = False
        self.inertia = Inertia()
        apply_theme(root)
        root.iconbitmap(str(HERE / "linea40.ico"))
        root.title("LiNEA40  ·  Layer Monitor")
        root.attributes("-topmost", True)
        root.configure(bg="#191c22")
        root.geometry("1040x365+40+50")
        root.minsize(720, 300)
        bar = tk.Frame(root, bg="#191c22")
        bar.pack(fill="x", padx=12, pady=(8, 2))
        tk.Label(bar, text="LiNEA40", fg="#f3f5f8", bg="#191c22",
                 font=("Segoe UI", 13, "bold")).pack(side="left")
        self.choice = ttk.Combobox(bar, state="readonly", width=17)
        self.choice.pack(side="left", padx=12)
        self.choice.bind("<<ComboboxSelected>>", lambda _: self.draw())
        self.status = tk.Label(bar, text="接続を確認中", fg="#bcd0cb", bg="#191c22", anchor="w", font=("Yu Gothic UI", 11, "bold"))
        self.status.pack(side="left", fill="x", expand=True)
        self.settings = ttk.Frame(root,padding=(10,2))
        settings = ttk.Frame(self.settings)
        settings.pack(fill="x")
        coach_controls = ttk.Frame(self.settings)
        coach_controls.pack(fill="x")
        def toggle_settings():
            if self.settings.winfo_manager():
                self.settings.pack_forget()
            else:
                self.settings.pack(after=bar, fill="x")
        ttk.Button(bar, text="⚙  設定", command=toggle_settings).pack(side="right")
        self.show_keys = tk.BooleanVar(value=True)
        ttk.Button(settings,text="通信ログ",command=self.open_logs).pack(side="right",padx=3)
        self.key_toggle = ttk.Checkbutton(settings, text="押下表示", variable=self.show_keys,
                                          command=self.toggle_keys)
        self.key_toggle.pack(side="right", padx=4)
        self.inertia_on = tk.BooleanVar(value=False)
        self.inertia_toggle = ttk.Checkbutton(settings, text="慣性", variable=self.inertia_on,
                                              command=self.toggle_inertia, state="disabled")
        self.inertia_toggle.pack(side="right", padx=4)
        ttk.Button(settings, text="↻  再接続", command=lambda: self.connection.reconnect()).pack(side="right", padx=4)
        self.show_combos = tk.BooleanVar(value=True)
        ttk.Checkbutton(settings, text="コンボ", variable=self.show_combos, command=self.draw).pack(side="right")
        footer = tk.Frame(root, bg="#191c22")
        footer.pack(side="bottom", fill="x", padx=12, pady=(0,4))
        self.stats_window = None
        self.trainer = None
        self.recording = tk.BooleanVar(value=True)
        self.record_toggle = ttk.Checkbutton(footer, text="記録（接続待ち）", variable=self.recording,
                                             command=self.toggle_recording)
        self.record_toggle.pack(side="left")
        self.stats_button = ttk.Button(footer, style="Nav.TButton", text="▥  キー使用統計  F7", command=self.open_stats)
        self.stats_button.pack(side="left", padx=6)
        self.trainer_button = ttk.Button(footer, style="Nav.TButton", text="⌨  タイピング練習  F6", command=self.toggle_trainer)
        self.trainer_button.pack(side="left")
        root.bind("<F6>", self.toggle_trainer)
        root.bind("<F7>", self.open_stats)
        self.panel = None
        self.report_keys = False
        self.usage = None
        try:
            self.usage = KeyUsage(Path(os.environ["LOCALAPPDATA"])/"LiNEA40-Overlay"/"key-usage.sqlite3")
            self.toggle_recording()
        except (OSError, sqlite3.Error) as exc:
            self.recording.set(False)
            self.record_toggle.configure(state="disabled", text=f"記録を開始できません（{exc}）")
            self.stats_button.configure(state="disabled")
        self.detail = tk.Label(footer, bg="#191c22", fg="#aee1d3", font=("Yu Gothic UI", 10))
        self.detail.pack(side="left", expand=True)
        strip = ttk.Frame(root,padding=(10,0))
        strip.pack(side="bottom",fill="x")
        self.legends = {}
        self.legend_colors = {}
        self.effect_mask = None
        self.coach = Coach(self, coach_controls, strip)
        self.coach.rhythm.trace_add("write", self.sync_effects)
        self.sync_effects()
        self.canvas = tk.Canvas(root, bg="#191c22", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, padx=9, pady=7)
        self.combo_targets = {}
        self.hover_combo = ()
        self.canvas.bind("<Motion>", self.combo_motion)
        self.canvas.bind("<Leave>", lambda _: self.set_hover(()))
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.choices()
        self.poll()

    def sync_effects(self, *_):
        if self.coach.rhythm.get():
            want_effects.set()
        else:
            want_effects.clear()
        self.effect_mask = None
        self.coach.reset_input()

    def practice_effect(self, event):
        if self.live and self.report_keys and self.effect_mask is not None:
            return
        if self.coach.rhythm.get() and (event.char and event.char.isprintable() or event.keysym == "BackSpace"):
            self.coach.strike(time.monotonic(), event.keysym != "BackSpace", event.keysym == "BackSpace")

    def choices(self):
        self.choice["values"] = ["自動追従"] + [layer_name(x[0]) for x in self.model["layers"]]
        self.choice.current(0)

    def open_stats(self, event=None):
        if self.usage and not self.stats_button.instate(["disabled"]):
            self.show_panel("stats")
        return "break"

    def toggle_trainer(self, event=None):
        self.show_panel("trainer")
        return "break"

    def show_panel(self, name):
        root = self.root
        if self.panel == name:
            if name == "stats" and self.trainer is not None:
                self.show_panel("trainer")
                return
            self.close_panels()
            (self.trainer_button if name == "trainer" else self.stats_button).focus_set()
            return
        if self.panel is None:
            root.update_idletasks()
            self.monitor_geometry = root.geometry() if root.state() == "normal" else None
            self.monitor_minimum = root.minsize()
            self.monitor_size = root.winfo_width(), root.winfo_height()
        elif self.panel == "trainer":
            self.trainer.win.pack_forget()
        else:
            self.stats_window.close()
            self.stats_window = None

        if name == "trainer":
            if self.trainer is None:
                self.trainer = Trainer(root, self.model, short, layer_name,
                                       Path(os.environ["LOCALAPPDATA"])/"LiNEA40-Overlay",
                                       self.toggle_trainer, self.open_stats, self.usage, self.practice_effect)
            want_practice.set()
            frame = self.trainer.win
            root.update_idletasks()
            height = max(340, self.trainer.practice.winfo_reqheight(), self.trainer.scores.winfo_reqheight())
        else:
            self.stats_window = UsageWindow(root, self.usage, caption, layer_name)
            frame = self.stats_window.win
            height = 320
        self.panel = name
        frame.configure(height=height)
        frame.pack_propagate(False)
        frame.pack(side="bottom", fill="x", before=self.canvas)
        limit = root.winfo_screenheight()-80
        root.minsize(self.monitor_minimum[0], min(limit, self.monitor_minimum[1]+height))
        if self.monitor_geometry and root.state() == "normal":
            width, original_height = self.monitor_size
            expanded = min(limit, original_height+height)
            y = max(0, min(root.winfo_y(), root.winfo_screenheight()-expanded-70))
            root.geometry(f"{width}x{expanded}+{root.winfo_x()}+{y}")
        self.trainer_button.configure(text="練習を閉じる (F6)" if name=="trainer" else "⌨  タイピング練習  F6")
        self.stats_button.configure(text="統計を閉じる (F7)" if name=="stats" else "▥  キー使用統計  F7")
        if name == "trainer" and self.trainer.started is not None:
            self.trainer.entry.focus_set()
        else:
            frame.focus_set()

    def close_panels(self):
        want_practice.clear()
        if self.trainer:
            self.trainer.close()
            self.trainer = None
        if self.stats_window:
            self.stats_window.close()
            self.stats_window = None
        if self.panel is not None:
            self.root.minsize(*self.monitor_minimum)
            if self.root.state() == "normal" and self.monitor_geometry:
                self.root.geometry(self.monitor_geometry)
        self.panel = None
        self.trainer_button.configure(text="⌨  タイピング練習  F6")
        self.stats_button.configure(text="▥  キー使用統計  F7")

    def close(self):
        self.close_panels()
        self.diagnostics.flush(float("inf"))
        self.diagnostics.write("アプリ終了")
        if self.usage:
            self.usage.release()
            self.usage.db.close()
        self.connection.close()

    def toggle_recording(self):
        if self.recording.get():
            try:
                self.usage.acquire()
            except OSError:
                self.recording.set(False)
                self.record_toggle.configure(text="記録停止（他の起動分を確認）")
                return
            want_record.set()
            if self.live and self.usage.layout is None:
                try:
                    self.usage.select_layout(self.model)
                except sqlite3.Error as exc:
                    self.record_failed(exc)
                    return
        else:
            self.usage.previous = None
            self.usage.reset_rhythm()
            self.usage.release()
            want_record.clear()
        self.record_status()

    def record_status(self):
        if self.usage:
            active = self.live and self.report_keys and self.usage.previous is not None
            self.record_toggle.configure(text=("記録中" if active else "記録（通知待ち）")
                                         if self.recording.get() else "記録停止")

    def open_logs(self):
        try:
            os.startfile(self.diagnostics.folder)
        except OSError:
            self.status.config(text="通信ログを開けません")

    def reset_input_state(self):
        self.effect_mask = self.last_keys = None
        if self.trainer:
            self.trainer.hand_mask = self.trainer.last_hand = None
        self.coach.reset_input()
        if self.usage:
            self.usage.previous = None
            self.usage.reset_rhythm()
        self.inertia.reset()
        self.pressed = 0
        self.flash_until.clear()

    def poll(self):
        now = time.monotonic()
        if self.poll_due is not None:
            self.diagnostics.ui_peak = max(self.diagnostics.ui_peak, round((now-self.poll_due)*1000))
        self.diagnostics.flush(now)
        changed = False
        while True:
            try:
                kind, value = events.get_nowait()
            except queue.Empty:
                break
            if kind == "read_ms":
                self.diagnostics.sample(value)
                continue
            if kind == "layout":
                self.reset_input_state()
                self.waiting = False
                self.diagnostics.write("配列受信")
                ball_modes = value.get("trackball")
                stats_version = value.get("action_stats",0)
                if value.get("layers") == self.snapshot["layers"] and value.get("positions") == self.snapshot["positions"]:
                    value = {**self.snapshot, **value}
                value["trackball"] = ball_modes
                value["action_stats"] = stats_version
                self.pressed = 0
                self.flash_until.clear()
                self.model = value
                with suppress(OSError):
                    with tempfile.NamedTemporaryFile(dir=self.cached_layout.parent,mode="w",
                                                     encoding="utf-8",delete=False) as out:
                        json.dump(value,out,ensure_ascii=False)
                    Path(out.name).replace(self.cached_layout)
                if self.trainer and self.trainer.win.winfo_exists():
                    self.trainer.set_layout(value)
                if self.usage:
                    try:
                        self.usage.select_layout(value)
                    except sqlite3.Error as exc:
                        self.record_failed(exc)
                self.choices()
            elif kind == "resolved":
                if self.usage and self.recording.get() and self.live and not self.waiting:
                    try:
                        self.usage.resolved(*value)
                    except sqlite3.Error as exc:
                        self.record_failed(exc)
                continue
            elif kind == "keys_reset":
                self.reset_input_state()
                continue
            elif kind in ("keys", "keys_sample"):
                if self.waiting:
                    continue
                value, stamp = value if kind == "keys" else (value, None)
                if kind == "keys_sample" and self.last_keys is not None and value != self.last_keys:
                    self.diagnostics.mismatches += 1
                    self.flash_until.clear()
                    self.inertia.reset()
                self.last_keys = value
                if self.trainer:
                    self.trainer.hand_sample(value, kind == "keys" and self.live, stamp)
                if self.coach.rhythm.get():
                    if kind == "keys" and self.live and self.effect_mask != value:
                        layer = self.mask.bit_length()-1
                        self.coach.input(self.effect_mask, value, stamp, self.model["layers"][layer][1])
                    elif kind == "keys_sample" and value != self.effect_mask:
                        self.coach.reset_input()
                    self.effect_mask = value
                if self.usage:
                    try:
                        # A matching heartbeat confirms state without creating an input edge.
                        if kind != "keys_sample" or value != self.usage.previous:
                            first = self.usage.previous is None
                            self.usage.observe(value, self.mask.bit_length()-1,
                                               kind == "keys" and self.recording.get() and self.live, stamp, hidden=self.coach.hidden)
                            if first:
                                self.record_status()
                    except sqlite3.Error as exc:
                        self.record_failed(exc)
                if self.show_keys.get():
                    rising = value & ~self.pressed
                    while rising:
                        bit = rising & -rising
                        self.flash_until[bit] = time.monotonic() + 0.09
                        rising ^= bit
                self.pressed = value if self.show_keys.get() else 0
                continue
            elif kind == "key_status":
                if value == "別プロファイル待機":
                    self.waiting = True
                    self.reset_input_state()
                    self.mask, self.live = 1, False
                    self.status.config(text=value)
                    self.diagnostics.write(value)
                    changed = True
                elif self.waiting and value == "対応":
                    self.waiting = False
                    self.diagnostics.write("選択プロファイル復帰")
                self.report_keys = value == "対応"
                self.record_status()
                self.key_toggle.configure(text="押下表示" if value == "対応" else "押下表示（" + value + "）")
                continue
            elif kind in ("mask","layer_event"):
                if self.waiting:
                    continue
                stamp = None
                if kind == "layer_event":
                    value, stamp = value
                value = (value & ((1 << len(self.model["layers"]))-1)) or 1
                if value != self.mask:
                    self.inertia.reset()
                if not self.live:
                    self.diagnostics.write("実機接続")
                if self.usage and self.recording.get() and self.live and value != self.mask:
                    self.usage.layer_changed(value.bit_length()-1,stamp)
                    if stamp is not None:
                        try:
                            self.usage.layer_entries(value & ~self.mask)
                        except sqlite3.Error as exc:
                            self.record_failed(exc)
                changed |= not self.live or self.mask != value
                self.mask, self.live = value, True
                self.record_status()
                continue
            elif kind == "motion":
                stamp, dx, dy, layer, received = value
                if (self.inertia_on.get() and self.live and self.mask.bit_length()-1 == layer
                        and time.monotonic() - received < 0.10):
                    self.inertia.motion(stamp, dx, dy, received)
                continue
            elif kind == "motion_support":
                if not value:
                    self.inertia_on.set(False)
                    self.toggle_inertia()
                self.inertia_toggle.configure(state="normal" if value else "disabled",
                                              text="慣性" if value else "慣性（右手FW更新）")
                continue
            elif kind == "motion_ready":
                self.inertia_toggle.configure(text="慣性" if value else "慣性（再試行中）")
                continue
            else:
                if self.live or self.waiting:
                    self.diagnostics.write("接続終了")
                if kind == "offline":
                    if value in ("再接続中","機器を検索中","LiNEA40 に接続中","通知サービスを検索中",
                                 "配列を受信中","レイヤー通知を登録中"):
                        self.diagnostics.write(value)
                    else:
                        self.diagnostics.errors += 1
                        self.diagnostics.write("通信エラー・再試行")
                self.waiting = False
                self.reset_input_state()
                self.report_keys = False
                self.inertia.reset()
                self.inertia_toggle.configure(state="disabled")
                self.pressed = 0
                self.flash_until.clear()
                self.mask, self.live = 1, False
                self.record_status()
                self.status.config(text=value)
            changed = True
        if changed:
            self.draw()
        if self.flash_until or self.paint_mask != self.pressed:
            self.paint_keys()
        if self.live and self.inertia_on.get():
            self.inertia.advance(time.monotonic())
        if self.live and self.recording.get() and self.usage and self.usage.previous is not None:
            self.usage.pointer_sample(self.root.winfo_pointerxy())
        self.coach.tick()
        delay = 12 if self.inertia.stamp is not None else (20 if self.flash_until else (50 if self.live else 150))
        if (self.coach.rhythm.get() and not self.coach.hidden and self.coach.scene_stamp is not None
                and time.monotonic() - self.coach.scene_stamp < 0.35):
            delay = min(delay, 32)
        self.poll_due = time.monotonic()+delay/1000
        self.root.after(delay, self.poll)

    def record_failed(self, exc):
        self.recording.set(False)
        self.toggle_recording()
        self.usage.layout = None
        self.record_toggle.configure(text=f"保存エラー（{exc}）")

    def toggle_inertia(self):
        self.inertia.reset()
        if self.inertia_on.get():
            want_motion.set()
        else:
            want_motion.clear()
            self.inertia_toggle.configure(text="慣性")

    def draw(self):
        layers = self.model["layers"]
        preview = self.choice.current() - 1
        mask = self.mask if preview < 0 else 1 | (1 << preview)
        active = [i for i in reversed(range(len(layers))) if mask & (1 << i)] or [0]
        if preview >= 0 or self.live:
            prefix = "プレビュー" if preview >= 0 else "実機"
            self.status.config(text=prefix + "   /   " + layer_name(layers[active[0]][0]))
        elif self.choice.current() == 0 and self.status.cget("text").startswith("プレビュー"):
            self.status.config(text="未接続 · 同梱配列または直近の実機配列")
        c = self.canvas
        self.hover_combo = ()
        self.combo_targets.clear()
        c.delete("all")
        pos = self.model["positions"]
        sx = c.winfo_width()/max(x+w for w,h,x,y in pos)
        sy = c.winfo_height()/max(y+h for w,h,x,y in pos)
        turns = rotary(self.model, active)
        self.detail.config(text=("ロータリー     ↻ " + turns[0] + "       ↺ " + turns[1]) if turns else "ロータリー情報なし")
        self.key_shapes.clear()
        self.legends.clear()
        self.legend_colors.clear()
        self.paint_mask = 0
        for idx, (w,h,x,y) in enumerate(pos):
            source = next((i for i in active if layers[i][1][idx] != "trans"), active[-1])
            key = layers[source][1][idx]
            native = source == active[0] and key != "none"
            x1,y1,x2,y2 = x*sx+2,y*sy+2,(x+w)*sx-2,(y+h)*sy-2
            shape = c.create_rectangle(x1,y1,x2,y2, fill="#2b3039" if native else "#20242b",
                               outline="#48515e" if native else "#323841")
            self.key_shapes[idx] = (shape, "#2b3039" if native else "#20242b")
            label = caption(key, layers)
            if idx == 33:
                if turns:
                    label = "↻ " + turns[0] + "\n↺ " + turns[1]
                else:
                    label = "◉ ダイヤル"
                if key not in ("none", "trans"):
                    label += "\n押す " + caption(key, layers).replace("\n", " / ")
            size = max(7, min(12, int((x2-x1)*1.32/max(4,max(map(len,label.splitlines()))))))
            legend = c.create_text((x1+x2)/2,(y1+y2)/2,text=label,justify="center",
                          fill="#f5f7fa" if native else "#aeb7c3", font=("Segoe UI",size))

            if idx != 33 and key not in ("none","trans"):
                self.legends[idx] = legend
                self.legend_colors[idx] = "#f5f7fa" if native else "#aeb7c3"
        self.coach.apply_fade(active[0])
        if self.show_combos.get():
            self.draw_combos(active[0], pos, sx, sy)
        # One unpopulated 1U slot between Enter and Kana on the right thumb row.
        cx, cy = 950*sx, 350*sy
        radius = min(46*sx, 46*sy)
        modes = self.model.get("trackball") or []
        label = modes[active[0]] if active[0] < len(modes) else "ボール\n情報なし"
        c.create_oval(cx-radius, cy-radius, cx+radius, cy+radius,
                      fill="#202e37", outline="#6ba6b4", width=2)
        c.create_text(cx, cy, text=label, justify="center", fill="#dbf6ef",
                      font=("Yu Gothic UI", max(7, min(11, int(radius/2.7))), "bold"))
        self.paint_keys()

    def toggle_keys(self):
        if self.show_keys.get():
            want_keys.set()
        else:
            want_keys.clear()
            self.pressed = 0
        self.flash_until.clear()
        self.paint_keys()

    def paint_keys(self):
        now = time.monotonic()
        mask = self.pressed if self.show_keys.get() else 0
        for bit, until in list(self.flash_until.items()):
            if until <= now:
                del self.flash_until[bit]
            elif self.show_keys.get():
                mask |= bit
        changed = mask ^ self.paint_mask
        while changed:
            bit = changed & -changed
            entry = self.key_shapes.get(bit.bit_length()-1)
            if entry:
                shape, normal = entry
                self.canvas.itemconfigure(shape, fill="#216779" if mask & bit else normal)
            changed ^= bit
        self.paint_mask = mask

    def draw_combos(self, layer, pos, sx, sy):
        canvas = self.canvas
        for n, combo in enumerate(self.model.get("combos", [])):
            if combo["layers"] and layer not in combo["layers"]:
                continue
            positions = combo["positions"]
            boxes = [pos[i] for i in positions]
            xs = [(x+w/2)*sx for w,h,x,y in boxes]
            ys = [(y+h*0.74)*sy for w,h,x,y in boxes]
            # Non-adjacent chords use a second lane to clear neighbouring badges.
            if max(xs)-min(xs) > 1.5*min(box[0] for box in boxes)*sx:
                ys = [(y+h*0.20)*sy for w,h,x,y in boxes]
            tag = "combo_" + str(n)
            color = "#e4bc76"
            if len(xs) > 1:
                canvas.create_line(*[v for pair in zip(xs,ys) for v in pair],
                                   fill=color, width=1, tags=(tag,))
            for x,y in zip(xs,ys):
                canvas.create_oval(x-2,y-2,x+2,y+2, fill=color, outline="", tags=(tag,))
            x,y = sum(xs)/len(xs),sum(ys)/len(ys)
            label = caption(combo["key"], self.model["layers"]).replace("\n"," ")
            item = canvas.create_text(x,y,text=label,fill=color,font=("Yu Gothic UI",8),
                                      tags=(tag,"combo_text"))
            l,t,r,b = canvas.bbox(item)
            bg = canvas.create_rectangle(l-2,t,r+2,b,fill="#342e24",outline="#826b48",tags=(tag,))
            canvas.tag_lower(bg,item)
            self.combo_targets[tag] = tuple(positions)

    def combo_motion(self, event):
        tags = self.canvas.gettags("current")
        self.set_hover(next((self.combo_targets[t] for t in tags if t in self.combo_targets), ()))

    def set_hover(self, positions):
        if positions != self.hover_combo:
            self.highlight(self.hover_combo, False)
            self.highlight(positions, True)
            self.hover_combo = positions

    def highlight(self, positions, on):
        for pos in positions:
            item = self.key_shapes.get(pos)
            if item:
                self.canvas.itemconfigure(item[0], outline="#f6ce79" if on else "#48515e",
                                          width=3 if on else 1)


if __name__ == "__main__":
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LiNEA40.LayerMonitor")
    root = tk.Tk()
    ui = Overlay(root)
    ui.connection = Connection(root)
    root.protocol("WM_DELETE_WINDOW", ui.close)
    root.mainloop()
