#include <zephyr/bluetooth/gatt.h>
#include <zephyr/sys/byteorder.h>
#include <zmk/event_manager.h>
#include <zmk/events/layer_state_changed.h>
#include <zmk/keymap.h>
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

BT_GATT_SERVICE_DEFINE(linea_overlay, BT_GATT_PRIMARY_SERVICE(UUID(0)),
    BT_GATT_CHARACTERISTIC(UUID(1), BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_READ_ENCRYPT, state_read, NULL, NULL),
    BT_GATT_CCC(NULL, BT_GATT_PERM_READ_ENCRYPT | BT_GATT_PERM_WRITE_ENCRYPT),
    LAYOUT_ATTRS);

static int layer_changed(const zmk_event_t *event) {
    uint8_t state[4];
    sys_put_le32(zmk_keymap_layer_state() | BIT(zmk_keymap_layer_default()), state);
    bt_gatt_notify(NULL, &linea_overlay.attrs[2], state, sizeof(state));
    return ZMK_EV_EVENT_BUBBLE;
}
ZMK_LISTENER(linea_overlay_listener, layer_changed);
ZMK_SUBSCRIPTION(linea_overlay_listener, zmk_layer_state_changed);
