if(CONFIG_ZMK_SPLIT_ROLE_CENTRAL AND CONFIG_BT)
  set(gen "${CMAKE_CURRENT_BINARY_DIR}/overlay_layout.inc")
  set(src "${ZMK_CONFIG}/LiNEA40.keymap")
  set(geom "${ZMK_CONFIG}/boards/shields/LiNEA40/LiNEA40.dtsi")
  find_package(Python3 REQUIRED COMPONENTS Interpreter)
  add_custom_command(OUTPUT "${gen}"
    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/layout.py" "${src}" "${geom}" "${gen}"
    DEPENDS "${src}" "${geom}" "${CMAKE_CURRENT_SOURCE_DIR}/layout.py" VERBATIM)
  zephyr_library()
  target_link_options(zephyr_interface INTERFACE -Wl,--wrap=zmk_event_manager_raise)
  zephyr_library_include_directories("${CMAKE_CURRENT_BINARY_DIR}")
  zephyr_library_sources(layer_service.c "${gen}")
  set_source_files_properties(layer_service.c PROPERTIES OBJECT_DEPENDS "${gen}")
endif()
