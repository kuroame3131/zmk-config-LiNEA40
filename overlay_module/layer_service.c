#include <zephyr/bluetooth/gatt.h>
#include <zephyr/kernel.h>
#include <string.h>
#include <zephyr/sys/byteorder.h>
#include <zmk/ble.h>
#include <zmk/behavior.h>
#include <zmk/virtual_key_position.h>
#include <zmk/events/position_state_changed.h>
#include <zmk/event_manager.h>
#include <zmk/events/layer_state_changed.h>
#include <zmk/keymap.h>
#include <zmk/endpoints.h>
#include <drivers/input_processor.h>
#include <zephyr/dt-bindings/input/input-event-codes.h>
#include "overlay_layout.inc"

#define UUID(n) BT_UUID_DECLARE_128(BT_UUID_128_ENCODE(0x49eb91c0 + (n), 0x1596, 0x43d0, 0xb6d4, 0xe490c1626fc1))
static ssize_t state_read(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                          void *buf, uint16_t len, uint16_t offset) {
    uint8_t state[4];
    sys_put_le32(zmk_keymap_layer_state() | BIT(zmk_keymap_layer_default()), state);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, state, sizeof(state));
}

struct chunk { const uint8_t *data; uint16_t len; };
static ssize_t chunk_read(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                          void *buf, uint16_t len, uint16_t offset) {
    const struct chunk *chunk = attr->user_data;
    return bt_gatt_attr_read(conn, attr, buf, len, offset, chunk->data, chunk->len);
}

#define LAYOUT_CHUNK(i) BT_GATT_CHARACTERISTIC(UUID(2), BT_GATT_CHRC_READ, BT_GATT_PERM_READ_ENCRYPT, chunk_read, NULL, ((struct chunk[]){{chunk_##i, sizeof(chunk_##i)}}))

static uint64_t pressed;
static struct k_spinlock pressed_lock;

static ssize_t keys_read(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                         void *buf, uint16_t len, uint16_t offset) {
    struct bt_conn *active = zmk_ble_active_profile_conn();
    bool allowed = active && conn == active;
    if (active) bt_conn_unref(active);
    if (!allowed) return BT_GATT_ERR(BT_ATT_ERR_AUTHORIZATION);
    uint8_t state[8];
    k_spinlock_key_t lock = k_spin_lock(&pressed_lock);
    sys_put_le64(pressed, state);
    k_spin_unlock(&pressed_lock, lock);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, state, sizeof(state));
}

BT_GATT_SERVICE_DEFINE(linea_overlay, BT_GATT_PRIMARY_SERVICE(UUID(0)),
    BT_GATT_CHARACTERISTIC(UUID(1), BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_READ_ENCRYPT, state_read, NULL, NULL),
    BT_GATT_CCC(NULL, BT_GATT_PERM_READ_ENCRYPT | BT_GATT_PERM_WRITE_ENCRYPT),
    LAYOUT_ATTRS,
    BT_GATT_CHARACTERISTIC(UUID(3), BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_READ_ENCRYPT, keys_read, NULL, NULL),
    BT_GATT_CCC(NULL, BT_GATT_PERM_READ_ENCRYPT | BT_GATT_PERM_WRITE_ENCRYPT),
    BT_GATT_CHARACTERISTIC(UUID(4), BT_GATT_CHRC_NOTIFY, BT_GATT_PERM_NONE, NULL, NULL, NULL),
    BT_GATT_CCC(NULL, BT_GATT_PERM_READ_ENCRYPT | BT_GATT_PERM_WRITE_ENCRYPT));

/* Display traffic must never wait for an ATT buffer in the input/report path.
 * Snapshots can be lost under load: the monitor periodically reads keys/layers.
 * Scroll telemetry is optional and old motion must not be replayed. */
struct overlay_update {
    const struct bt_gatt_attr *attr;
    uint32_t created;
    uint8_t profile, len, data[9];
};

K_MSGQ_DEFINE(overlay_updates, sizeof(struct overlay_update), 12, 4);

static void queue_update(const struct bt_gatt_attr *attr, const uint8_t *data, uint8_t len) {
    struct overlay_update update = {
        .attr = attr, .created = k_uptime_get_32(),
        .profile = zmk_ble_active_profile_index(), .len = len,
    };
    memcpy(update.data, data, len);
    (void)k_msgq_put(&overlay_updates, &update, K_NO_WAIT);
}

static void notify_worker(void *unused1, void *unused2, void *unused3) {
    struct overlay_update update;
    for (;;) {
        k_msgq_get(&overlay_updates, &update, K_FOREVER);
        if (k_uptime_get_32() - update.created > 80 ||
            update.profile != zmk_ble_active_profile_index()) {
            continue;
        }
        struct bt_conn *conn = zmk_ble_active_profile_conn();
        if (conn) {
            if (zmk_ble_profile_index(bt_conn_get_dst(conn)) == update.profile &&
                bt_gatt_is_subscribed(conn, update.attr, BT_GATT_CCC_NOTIFY)) {
                bt_gatt_notify(conn, update.attr, update.data, update.len);
            }
            bt_conn_unref(conn);
        }
    }
}

K_THREAD_DEFINE(overlay_tx, CONFIG_ZMK_BLE_THREAD_STACK_SIZE, notify_worker, NULL, NULL, NULL,
                K_PRIO_PREEMPT(CONFIG_NUM_PREEMPT_PRIORITIES - 1), 0, 0);

/* Report the decisions ZMK actually made, including quick taps and combos.
 * Four-byte frames share the keys subscription with eight-byte snapshots. */
#define COMBO_BINDING(node) ZMK_KEYMAP_EXTRACT_BINDING(0, node),
static const struct zmk_behavior_binding combo_bindings[] = {
    DT_FOREACH_CHILD(DT_PATH(combos), COMBO_BINDING)
};
static ATOMIC_DEFINE(layer_taps, ZMK_KEYMAP_LEN);

static void report_action(uint8_t kind, uint8_t index, uint8_t layer) {
    uint8_t frame[] = {0xa1, kind, index, layer};
    queue_update(&linea_overlay.attrs[linea_overlay.attr_count - 5], frame, sizeof(frame));
}

int __real_zmk_behavior_invoke_binding(const struct zmk_behavior_binding *binding,
                                       struct zmk_behavior_binding_event event, bool down);

int __wrap_zmk_behavior_invoke_binding(const struct zmk_behavior_binding *binding,
                                       struct zmk_behavior_binding_event event, bool down) {
    uint32_t pos = event.position;
    bool physical = pos < ZMK_KEYMAP_LEN;
    bool lt = physical && !strcmp(binding->behavior_dev, DEVICE_DT_NAME(DT_NODELABEL(lt)));
    if (lt && down) {
        atomic_set_bit(layer_taps, pos);
    }
    uint8_t layer = zmk_keymap_highest_layer_active();
    int result = __real_zmk_behavior_invoke_binding(binding, event, down);
    if (lt && (!down || result != 0)) {
        atomic_clear_bit(layer_taps, pos);
    }
    if (!down || result != 0 || lt) {
        return result;
    }
    if (physical && atomic_test_bit(layer_taps, pos)) {
        if (!strcmp(binding->behavior_dev, DEVICE_DT_NAME(DT_NODELABEL(kp)))) {
            report_action(1, pos, layer);
        } else if (!strcmp(binding->behavior_dev, DEVICE_DT_NAME(DT_NODELABEL(mo)))) {
            report_action(2, pos, layer);
        }
    } else if (pos >= ZMK_VIRTUAL_KEY_POSITION_COMBO(0)) {
        /* Match output instead of relying on the compiler's __COUNTER__ offset. */
        for (size_t i = 0; i < ARRAY_SIZE(combo_bindings); i++) {
            const struct zmk_behavior_binding *combo = &combo_bindings[i];
            if (combo->param1 == binding->param1 && combo->param2 == binding->param2 &&
                !strcmp(combo->behavior_dev, binding->behavior_dev)) {
                report_action(3, i, layer);
                break;
            }
        }
    }
    return result;
}

/* The desktop inertia protocol uses 16 units per standard wheel tick. */
static int observe_scroll(const struct device *dev, struct input_event *evt,
                          uint32_t p1, uint32_t p2, struct zmk_input_processor_state *state) {
    static int dx, dy;
    static uint32_t last, last_event;
    if (evt->type != INPUT_EV_REL ||
        (evt->code != INPUT_REL_WHEEL && evt->code != INPUT_REL_HWHEEL))
        return ZMK_INPUT_PROC_CONTINUE;
    uint32_t now = k_uptime_get_32();
    if (now - last_event > 80) dx = dy = 0;
    last_event = now;
    if (evt->code == INPUT_REL_HWHEEL) dx += 16 * evt->value;
    else dy += 16 * evt->value;
    if (!evt->sync || now - last < 24) return ZMK_INPUT_PROC_CONTINUE;
    last = now;
    if ((dx || dy) && zmk_endpoints_selected().transport == ZMK_TRANSPORT_BLE) {
        uint8_t packet[9];
        sys_put_le32(now, packet);
        sys_put_le16(CLAMP(dx, -32767, 32767), packet + 4);
        sys_put_le16(CLAMP(dy, -32767, 32767), packet + 6);
        packet[8] = zmk_keymap_highest_layer_active();
        queue_update(&linea_overlay.attrs[linea_overlay.attr_count - 2], packet, sizeof(packet));
    }
    dx = dy = 0;
    return ZMK_INPUT_PROC_CONTINUE;
}

static struct zmk_input_processor_driver_api scroll_observer = {.handle_event = observe_scroll};
DEVICE_DT_DEFINE(DT_NODELABEL(overlay_scroll), NULL, NULL, NULL, NULL, POST_KERNEL,
                 CONFIG_KERNEL_INIT_PRIORITY_DEFAULT, &scroll_observer);

/* Observe the original edge before combos and hold-taps can capture it.
 * Replayed events use raise_at/raise_after and must not light a second time. */
int __real_zmk_event_manager_raise(zmk_event_t *event);
int __wrap_zmk_event_manager_raise(zmk_event_t *event) {
    const struct zmk_position_state_changed *p = as_zmk_position_state_changed(event);
    if (p && p->position < 41) {
        uint8_t state[8];
        uint64_t bit = UINT64_C(1) << p->position;
        k_spinlock_key_t lock = k_spin_lock(&pressed_lock);
        pressed = p->state ? (pressed | bit) : (pressed & ~bit);
        sys_put_le64(pressed, state);
        k_spin_unlock(&pressed_lock, lock);
        queue_update(&linea_overlay.attrs[linea_overlay.attr_count - 5], state, sizeof(state));
    }
    return __real_zmk_event_manager_raise(event);
}

static int layer_changed(const zmk_event_t *event) {
    uint8_t state[4];
    sys_put_le32(zmk_keymap_layer_state() | BIT(zmk_keymap_layer_default()), state);
    queue_update(&linea_overlay.attrs[2], state, sizeof(state));
    return ZMK_EV_EVENT_BUBBLE;
}
ZMK_LISTENER(linea_overlay_listener, layer_changed);
ZMK_SUBSCRIPTION(linea_overlay_listener, zmk_layer_state_changed);
