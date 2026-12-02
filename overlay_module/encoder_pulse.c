#define DT_DRV_COMPAT linea40_encoder_pulse

#include <drivers/behavior.h>
#include <dt-bindings/zmk/pointing.h>
#include <zephyr/input/input.h>
#include <zephyr/dt-bindings/input/input-event-codes.h>
#include <zmk/behavior.h>
#include <zmk/events/keycode_state_changed.h>

static int encoder_press(struct zmk_behavior_binding *binding,
                         struct zmk_behavior_binding_event event) {
    const struct device *dev = zmk_behavior_get_binding(binding->behavior_dev);
    if (*(const bool *)dev->config) {
        int direction = MOVE_Y_DECODE(binding->param1);
        if (direction == 0) {
            return 0;
        }
        // Use the existing listener so Symbol retains its half-speed scaler.
        return input_report_rel(DEVICE_DT_GET(DT_NODELABEL(msc)), INPUT_REL_WHEEL,
                                direction > 0 ? 2 : -2, true, K_NO_WAIT);
    }

    int err = raise_zmk_keycode_state_changed_from_encoded(binding->param1, true, event.timestamp);
    int release = raise_zmk_keycode_state_changed_from_encoded(binding->param1, false, event.timestamp);
    return err < 0 ? err : release;
}

static int encoder_release(struct zmk_behavior_binding *binding,
                           struct zmk_behavior_binding_event event) {
    return 0;
}

static const struct behavior_driver_api encoder_api = {
    .binding_pressed = encoder_press,
    .binding_released = encoder_release,
};

#define ENCODER_INST(n)                                                                        \
    static const bool wheel_##n = DT_INST_PROP(n, wheel);                                      \
    BEHAVIOR_DT_INST_DEFINE(n, NULL, NULL, NULL, &wheel_##n, POST_KERNEL,                       \
                            CONFIG_KERNEL_INIT_PRIORITY_DEFAULT, &encoder_api);

DT_INST_FOREACH_STATUS_OKAY(ENCODER_INST)
