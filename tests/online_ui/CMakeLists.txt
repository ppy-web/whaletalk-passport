cmake_minimum_required(VERSION 3.16)
project(online_ui_preview C)
get_filename_component(REPO_ROOT "${CMAKE_CURRENT_LIST_DIR}/../.." ABSOLUTE)
set(LV_BUILD_CONF_PATH "${CMAKE_CURRENT_LIST_DIR}/lv_conf.h" CACHE PATH "" FORCE)
set(CONFIG_LV_BUILD_DEMOS OFF CACHE BOOL "" FORCE)
set(CONFIG_LV_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
set(CONFIG_LV_USE_THORVG_INTERNAL OFF CACHE BOOL "" FORCE)
add_subdirectory("${REPO_ROOT}/managed_components/lvgl__lvgl" lvgl)
add_executable(preview preview.c "${REPO_ROOT}/main/online_state.c" "${REPO_ROOT}/main/online_onboarding.c" "${REPO_ROOT}/main/online_background_image.c"
    "${REPO_ROOT}/main/online_background_format.c"
    "${REPO_ROOT}/main/whale_avatar_view.c" "${REPO_ROOT}/main/whale_band.c"
    "${REPO_ROOT}/assets/characters/whale_avatar.c"
    "${REPO_ROOT}/assets/characters/whale_maid_avatar.c"
    "${REPO_ROOT}/assets/characters/claude_avatar.c"
    "${REPO_ROOT}/assets/characters/chatgpt_avatar.c"
    "${REPO_ROOT}/assets/characters/hakimi_avatar.c"
    "${REPO_ROOT}/assets/backgrounds/whale_backgrounds.c"
    "${REPO_ROOT}/assets/ui/home_foreground.c" "${REPO_ROOT}/assets/ui/claude_foreground.c" "${REPO_ROOT}/assets/ui/chatgpt_foreground.c"
    "${REPO_ROOT}/assets/ui/hakimi_foreground.c"
    "${REPO_ROOT}/assets/fonts/mouthy_bean_zh_12.c" "${REPO_ROOT}/assets/fonts/mouthy_bean_zh_16.c"
    "${REPO_ROOT}/assets/fonts/whaletalk_ssid_symbols.c"
    "${REPO_ROOT}/assets/fonts/whaletalk_address_20.c")
target_include_directories(preview PRIVATE "stubs" "${REPO_ROOT}/main")
target_compile_options(preview PRIVATE -Wall -Wextra -Werror)
target_link_libraries(preview lvgl)
